"""Local web UI for LLM-RASPA.

    llmraspa-web            # serves http://127.0.0.1:8000

Flow: POST /api/search (LLM intent + MOF candidates) -> the user reviews the parameters and picks
a MOF -> POST /api/jobs starts a background simulation -> GET /api/jobs/{id} reports progress
and, when finished, the parsed results.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..config import Settings
from ..discovery import Candidate
from ..intent import Intent
from ..llm import LLMError
from ..preflight import PreflightError
from ..provenance import build_bundle
from ..runner import JobCancelled, point_progress
from ..workflow import WorkflowEngine

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
JOB_FILES = {"isotherm.png", "job.json", "METHODS.md", "provenance.json"}  # downloadable job files
MAX_CIF_BYTES = 5_000_000


class SearchRequest(BaseModel):
    query: str
    structure_id: str | None = None


class StructureUpload(BaseModel):
    filename: str
    cif: str


class PreviewRequest(BaseModel):
    intent: Intent
    mof: str
    structure_id: str | None = None


class JobRequest(PreviewRequest):
    query: str = ""
    force: bool = False  # run despite pre-flight errors


class Jobs:
    """In-memory job table. Simulations run one at a time: each already uses every CPU core."""

    def __init__(self, engine: WorkflowEngine):
        self.engine = engine
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1)

    def submit(self, req: JobRequest, candidate: Candidate) -> str:
        job_id = uuid.uuid4().hex[:12]
        n = len(req.intent.simulation.pressure.to_list() or [1]) if req.intent.simulation.pressure else 1
        with self._lock:
            self._jobs[job_id] = {"id": job_id, "status": "queued", "framework": candidate.name,
                                  "total": n, "done": 0, "points": [], "result": None, "error": None,
                                  "fraction": 0.0, "eta_s": None, "elapsed_s": 0, "_run": None,
                                  "_cancel": threading.Event(), "_queued_at": time.time()}
        self._pool.submit(self._run, job_id, req, candidate)
        return job_id

    def _update(self, job_id: str, **changes) -> None:
        with self._lock:
            self._jobs[job_id].update(changes)

    def _run(self, job_id: str, req: JobRequest, candidate: Candidate) -> None:
        self._update(job_id, status="running")

        def point_done(run: dict) -> None:
            with self._lock:
                job = self._jobs[job_id]
                job["done"] += 1
                job["points"].append({k: run.get(k) for k in
                                      ("requested_pressure_pa", "loading_absolute_mol_kg", "status")})

        def started(job_dir: Path, cfg) -> None:
            self._update(job_id, _run={"dir": job_dir, "init": cfg.init_cycles, "cycles": cfg.cycles,
                                       "started": time.time()})

        try:
            cancel = self._jobs[job_id]["_cancel"]
            if cancel.is_set():
                raise JobCancelled("Cancelled before it started")
            result = self.engine.simulate(req.intent, candidate, req.query, on_point_done=point_done,
                                          force=req.force, on_start=started, cancel=cancel)
            self._update(job_id, status="completed" if result["status"] == "completed" else "partial", result=result)
        except JobCancelled as exc:
            self._update(job_id, status="cancelled", error=str(exc))
        except PreflightError as exc:
            self._update(job_id, status="failed", error=str(exc))
        except Exception as exc:
            log.error("Job %s failed:\n%s", job_id, traceback.format_exc())
            self._update(job_id, status="failed", error=str(exc))

    def active(self) -> list[dict]:
        with self._lock:
            return [{"id": j["id"], "framework": j["framework"], "status": j["status"]}
                    for j in self._jobs.values() if j["status"] in {"queued", "running"}]

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise HTTPException(404, "Unknown job")
            self._jobs[job_id]["_cancel"].set()
        return {"id": job_id, "cancelling": True}

    def get(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise HTTPException(404, "Unknown job")
            job = dict(self._jobs[job_id])
        run = job.pop("_run")
        job.pop("_cancel")
        job.pop("_queued_at")
        if run:
            job["elapsed_s"] = round(time.time() - run["started"])
        if job["status"] == "running" and run:
            dirs = sorted(run["dir"].glob("p_*"))
            fractions = [point_progress(d, run["init"], run["cycles"]) for d in dirs] or [0.0]
            job["fraction"] = frac = sum(fractions) / max(len(fractions), job["total"])
            # Estimate speed only from progress made after the cycles started: RASPA's setup (reading the
            # structure, charge equilibration) can take a minute and would otherwise inflate the estimate.
            now = time.time()
            if frac > 0 and "first" not in run:
                run["first"] = (now, frac)
                self._update(job_id, _run=run)
            if "first" in run:
                t0, f0 = run["first"]
                if frac - f0 > 0.02 and now > t0:
                    job["eta_s"] = round((1 - frac) * (now - t0) / (frac - f0))
        elif job["status"] in {"completed", "partial"}:
            job["fraction"] = 1.0
        return job


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = WorkflowEngine(settings)
    jobs = Jobs(engine)
    app = FastAPI(title="LLM-RASPA")

    @app.on_event("startup")
    def warm_up() -> None:
        """Load the heavy libraries in the background once the server is listening, so start-up stays
        fast and the first request does not pay for them either."""
        def load() -> None:
            try:
                import google.genai  # noqa: F401  (~1 s)
                import matplotlib.pyplot  # noqa: F401  (~0.5 s)
                import mofdb_client  # noqa: F401
            except Exception:  # warm-up is best effort
                pass

        threading.Thread(target=load, name="warm-up", daemon=True).start()

    @app.get("/api/status")
    def status() -> dict:
        from .. import __version__
        from ..charges import eqeq_available

        return {"llm": settings.llm_model if settings.google_api_key else None,
                "raspa_dir": str(settings.raspa_dir) if settings.raspa_dir else None,
                "work_dir": str(settings.work_dir), "version": __version__, "eqeq": eqeq_available(),
                "runs": sum(1 for _ in settings.runs_dir.glob("*/job.json")) if settings.runs_dir.exists() else 0}

    # --- job history (persisted in runs/<name>/job.json) ----------------------------------------
    def job_folder(name: str) -> Path:
        if not re.fullmatch(r"[\w.-]+", name or "") or name.startswith("."):
            raise HTTPException(404)
        folder = settings.runs_dir / name
        if not (folder / "job.json").is_file():
            raise HTTPException(404, "Job not found")
        return folder

    def summarize_job(folder: Path) -> dict | None:
        try:
            d = json.loads((folder / "job.json").read_text())
        except (OSError, ValueError):
            return None
        cfg = d.get("config", {})
        p = sorted(cfg.get("pressures_pa") or [])
        return {
            "name": folder.name, "framework": d.get("framework"), "molecule": cfg.get("molecule"),
            "temperature_k": cfg.get("temperature_k"), "points": len(p),
            "p_min_bar": p[0] / 1e5 if p else None, "p_max_bar": p[-1] / 1e5 if p else None,
            "cycles": cfg.get("cycles"), "charge_method": cfg.get("charge_method"),
            "status": d.get("status"), "convergence": (d.get("convergence") or {}).get("status"),
            "benchmark": (d.get("benchmark") or {}).get("mean_abs_percent_diff"),
            "query": d.get("query"), "elapsed_s": d.get("elapsed_s"),
            # UTC with offset: WSL usually runs on UTC, so the window converts to the user's local time.
            "created": datetime.fromtimestamp((folder / "job.json").stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        }

    @app.get("/api/history")
    def history() -> list[dict]:
        if not settings.runs_dir.exists():
            return []
        folders = sorted((f for f in settings.runs_dir.iterdir() if (f / "job.json").is_file()),
                         key=lambda f: (f / "job.json").stat().st_mtime, reverse=True)
        return [s for s in (summarize_job(f) for f in folders[:500]) if s]

    @app.get("/api/history/{name}")
    def history_item(name: str) -> dict:
        d = json.loads((job_folder(name) / "job.json").read_text())
        d["name"] = name
        return d

    @app.get("/api/history/{name}/files/{file}")
    def history_file(name: str, file: str) -> FileResponse:
        if file not in JOB_FILES:
            raise HTTPException(404)
        path = job_folder(name) / file
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, filename=f"{name}_{file}")

    @app.get("/api/history/{name}/bundle.zip")
    def history_bundle(name: str) -> Response:
        folder = job_folder(name)
        cfg = json.loads((folder / "job.json").read_text())["config"]
        data = build_bundle(folder, settings.raspa_share, cfg["forcefield"], cfg["molecule_set"], cfg["molecule"])
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})

    def resolve(name: str, structure_id: str | None):
        try:
            candidate = engine.resolve(name, structure_id)
        except (KeyError, OSError):
            candidate = None
        if candidate is None:
            raise HTTPException(404, f"Structure {name} not found")
        return candidate

    @app.post("/api/structures")
    def upload(req: StructureUpload) -> dict:
        if len(req.cif.encode()) > MAX_CIF_BYTES:
            raise HTTPException(413, "CIF is larger than 5 MB.")
        try:
            return engine.structures.add(req.filename, req.cif, settings.simulate_executable(), settings.raspa_dir)
        except ValueError as exc:
            raise HTTPException(400, f"Could not read this CIF: {exc}") from exc

    @app.post("/api/search")
    def search(req: SearchRequest) -> dict:
        if not req.query.strip():
            raise HTTPException(400, "Type a request first.")
        try:
            intent = engine.extract(req.query)
            candidates = engine.candidates(intent, req.structure_id)
        except LLMError as exc:
            raise HTTPException(502, str(exc)) from exc
        except (KeyError, OSError) as exc:
            raise HTTPException(404, "Uploaded structure not found; upload it again.") from exc
        return {
            "intent": intent.model_dump(),
            "pressures_pa": intent.simulation.pressure.to_list() if intent.simulation.pressure else None,
            "candidates": [c.summary() for c in candidates],
        }

    @app.post("/api/preflight")
    def preflight(req: PreviewRequest) -> dict:
        try:
            return engine.preview(req.intent, resolve(req.mof, req.structure_id))
        except ValueError as exc:  # unknown molecule / force field, unreadable CIF
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/jobs")
    def start_job(req: JobRequest) -> dict:
        return {"id": jobs.submit(req, resolve(req.mof, req.structure_id))}

    @app.get("/api/active")
    def active() -> list[dict]:
        """Queued or running jobs (used by the desktop launcher before it shuts the server down)."""
        return jobs.active()

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        return jobs.get(job_id)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict:
        return jobs.cancel(job_id)

    @app.get("/api/jobs/{job_id}/files/{name}")
    def job_file(job_id: str, name: str) -> FileResponse:
        job = jobs.get(job_id)
        if name not in JOB_FILES or not job.get("result"):
            raise HTTPException(404)
        path = Path(job["result"]["job_dir"]) / name
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, filename=f"{job['framework']}_{name}")

    @app.get("/api/jobs/{job_id}/bundle.zip")
    def bundle(job_id: str) -> Response:
        job = jobs.get(job_id)
        if not job.get("result"):
            raise HTTPException(404)
        cfg = job["result"]["config"]
        data = build_bundle(Path(job["result"]["job_dir"]), settings.raspa_share, cfg["forcefield"],
                            cfg["molecule_set"], cfg["molecule"])
        name = Path(job["result"]["job_dir"]).name
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app


def main() -> None:
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(prog="llmraspa-web")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print(f"\n  LLM-RASPA web UI: http://{args.host}:{args.port}\n")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
