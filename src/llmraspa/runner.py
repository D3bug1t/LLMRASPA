"""Run RASPA, one isolated directory per pressure point, in parallel."""

from __future__ import annotations

import logging
import os
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Callable

from .parser import parse_run_dir
from .raspa_input import SimulationConfig, render_input

log = logging.getLogger(__name__)


def new_job_dir(runs_dir: Path, framework: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_dir = runs_dir / f"{stamp}_{framework}_{uuid.uuid4().hex[:6]}"
    job_dir.mkdir(parents=True)
    return job_dir


def _run_point(cfg: SimulationConfig, cif_text: str, run_dir: Path, simulate: str, raspa_dir: Path | None) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "simulation.input").write_text(render_input(cfg))
    # RASPA looks for <FrameworkName>.cif in the working directory first.
    (run_dir / f"{cfg.framework_name}.cif").write_text(cif_text)

    env = os.environ.copy()
    if raspa_dir is not None:
        env["RASPA_DIR"] = str(raspa_dir)
    with open(run_dir / "raspa.log", "w") as log_file:
        proc = subprocess.run([simulate, "simulation.input"], cwd=run_dir, stdout=log_file, stderr=subprocess.STDOUT, env=env)

    result = parse_run_dir(run_dir)
    result["requested_pressure_pa"] = cfg.pressures_pa[0]
    result["returncode"] = proc.returncode
    result["status"] = "success" if proc.returncode == 0 and result.get("finished") else "failed"
    if result["status"] == "failed":
        tail = (run_dir / "raspa.log").read_text(errors="ignore").splitlines()[-15:]
        result["log_tail"] = "\n".join(tail)
    return result


def run_job(
    cfg: SimulationConfig,
    cif_text: str,
    job_dir: Path,
    simulate: str,
    raspa_dir: Path | None = None,
    max_workers: int | None = None,
    on_point_done: Callable[[dict], None] | None = None,
) -> list[dict]:
    """Run every pressure in cfg.pressures_pa as an independent RASPA simulation."""
    pressures = cfg.pressures_pa
    workers = min(len(pressures), max_workers or os.cpu_count() or 1)
    log.info("Running %d RASPA simulation(s) on %d worker(s) in %s", len(pressures), workers, job_dir)

    # Threads are enough: each worker just waits on a RASPA subprocess.
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_run_point, cfg.at_pressure(p), cif_text, job_dir / f"p_{p:.10g}", simulate, raspa_dir): p
            for p in pressures
        }
        results = []
        for future in as_completed(futures):
            results.append(future.result())
            if on_point_done is not None:
                on_point_done(results[-1])
        results.sort(key=lambda r: r["requested_pressure_pa"])

    failed = [r for r in results if r["status"] != "success"]
    if failed:
        log.warning("%d of %d simulations failed", len(failed), len(results))
    return results
