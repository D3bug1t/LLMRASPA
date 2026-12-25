"""Local web UI for LLM-RASPA.

    llmraspa-web            # serves http://127.0.0.1:8000

Flow: POST /api/search (LLM intent + MOF candidates) -> the user reviews the parameters and picks
a MOF -> POST /api/jobs starts a background simulation -> GET /api/jobs/{id} reports progress
and, when finished, the parsed results.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..config import Settings
from ..discovery import Candidate
from ..intent import Intent
from ..llm import LLMError
from ..workflow import WorkflowEngine

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
JOB_FILES = {"isotherm.png", "job.json"}  # the only job files the UI may download


class SearchRequest(BaseModel):
    query: str


class JobRequest(BaseModel):
    query: str = ""
    intent: Intent
    mof: str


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
                                  "total": n, "done": 0, "points": [], "result": None, "error": None}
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

        try:
            result = self.engine.simulate(req.intent, candidate, req.query, on_point_done=point_done)
            self._update(job_id, status="completed" if result["status"] == "completed" else "partial", result=result)
        except Exception as exc:
            log.error("Job %s failed:\n%s", job_id, traceback.format_exc())
            self._update(job_id, status="failed", error=str(exc))

    def get(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._jobs:
                raise HTTPException(404, "Unknown job")
            return dict(self._jobs[job_id])


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = WorkflowEngine(settings)
    jobs = Jobs(engine)
    app = FastAPI(title="LLM-RASPA")

    @app.get("/api/status")
    def status() -> dict:
        return {"llm": settings.llm_model if settings.google_api_key else None,
                "raspa_dir": str(settings.raspa_dir) if settings.raspa_dir else None}

    @app.post("/api/search")
    def search(req: SearchRequest) -> dict:
        if not req.query.strip():
            raise HTTPException(400, "Type a request first.")
        try:
            intent = engine.extract(req.query)
            candidates = engine.candidates(intent)
        except LLMError as exc:
            raise HTTPException(502, str(exc)) from exc
        return {
            "intent": intent.model_dump(),
            "pressures_pa": intent.simulation.pressure.to_list() if intent.simulation.pressure else None,
            "candidates": [c.summary() for c in candidates],
        }

    @app.post("/api/jobs")
    def start_job(req: JobRequest) -> dict:
        candidate = engine.discovery.by_name(req.mof)
        if candidate is None:
            raise HTTPException(404, f"{req.mof} not found in MOFdb")
        return {"id": jobs.submit(req, candidate)}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        return jobs.get(job_id)

    @app.get("/api/jobs/{job_id}/files/{name}")
    def job_file(job_id: str, name: str) -> FileResponse:
        job = jobs.get(job_id)
        if name not in JOB_FILES or not job.get("result"):
            raise HTTPException(404)
        path = Path(job["result"]["job_dir"]) / name
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, filename=f"{job['framework']}_{name}")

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
