"""End-to-end pipeline: request -> intent -> MOF candidates -> RASPA runs -> parsed results."""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .discovery import Candidate, MofDiscovery
from .intent import Intent, IntentExtractor
from .llm import GeminiClient
from .parser import build_isotherm
from .plotting import plot_isotherm
from .raspa_input import build_config
from .runner import new_job_dir, run_job

log = logging.getLogger(__name__)


class WorkflowEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        llm = GeminiClient(settings.google_api_key, settings.llm_model) if settings.google_api_key else None
        self.extractor = IntentExtractor(llm)
        self.discovery = MofDiscovery()

    # --- individual stages -------------------------------------------------

    def extract(self, query: str) -> Intent:
        return self.extractor.extract(query)

    def candidates(self, intent: Intent) -> list[Candidate]:
        """MOFs to choose from: the named framework if the user gave one, else a database search."""
        if intent.simulation.framework_name:
            named = self.discovery.by_name(intent.simulation.framework_name)
            return [named] if named else []
        return self.discovery.search(intent.discovery, molecule=intent.simulation.molecule)

    def simulate(
        self, intent: Intent, candidate: Candidate, query: str = "",
        on_point_done: Callable[[dict], Any] | None = None,
    ) -> dict:
        s = self.settings
        cfg = build_config(intent.simulation, candidate, s.raspa_share)
        job_dir = new_job_dir(s.runs_dir, candidate.name)
        started = time.time()

        runs = run_job(cfg, candidate.cif, job_dir, s.simulate_executable(), s.raspa_dir, s.max_workers, on_point_done)
        isotherm = build_isotherm(runs)

        plot_file = None
        if len(isotherm) > 1:
            plot_file = plot_isotherm(isotherm, candidate.name, cfg.molecule, cfg.temperature_k, job_dir / "isotherm.png")

        result = {
            "status": "completed" if all(r["status"] == "success" for r in runs) else "partial",
            "framework": candidate.name,
            "candidate": candidate.summary(),
            "config": cfg.to_dict(),
            "runs": runs,
            "isotherm": isotherm,
            "isotherm_file": str(plot_file) if plot_file else None,
            "job_dir": str(job_dir),
            "elapsed_s": round(time.time() - started, 1),
        }
        manifest = {"query": query, "intent": intent.model_dump(), **result}
        (job_dir / "job.json").write_text(json.dumps(manifest, indent=2))
        return result

    # --- front ends --------------------------------------------------------

    def run_interactive(self, query: str, choose: Callable[[list[Candidate]], Candidate | None]) -> dict | None:
        intent = self.extract(query)
        found = self.candidates(intent)
        if not found:
            log.error("No MOFs found for this request.")
            return None
        chosen = choose(found)
        if chosen is None:
            return None
        return self.simulate(intent, chosen, query)

    def run_api(self, query: str, state: dict | None = None) -> dict:
        """Two-step, stateless protocol used by the web backend.

        Call 1 (no state): returns candidate MOFs and a state blob.
        Call 2 (state with "selected_mof"): runs the simulation for that MOF.
        """
        if not state or state.get("stage") != "awaiting_selection":
            intent = self.extract(query)
            found = self.candidates(intent)
            if not found:
                return {"status": "failed", "message": "No MOFs found"}
            return {
                "status": "awaiting_selection",
                "candidates": [c.summary() for c in found],
                "state": {
                    "stage": "awaiting_selection",
                    "query": query,
                    "intent": intent.model_dump(),
                    "candidates": [c.name for c in found],
                },
            }

        selected = state.get("selected_mof")
        if not selected or selected not in state.get("candidates", []):
            return {"status": "failed", "message": "Invalid or missing MOF selection"}

        intent = Intent.model_validate(state["intent"])
        candidate = self.discovery.by_name(selected)
        if candidate is None:
            return {"status": "failed", "message": f"Could not fetch {selected} from MOFdb"}

        result = self.simulate(intent, candidate, state.get("query", query))
        if result["isotherm_file"]:
            # The web frontend serves plots from <work_dir>/Plots under /plots/.
            self.settings.plots_dir.mkdir(parents=True, exist_ok=True)
            name = f"{Path(result['job_dir']).name}.png"
            shutil.copy(result["isotherm_file"], self.settings.plots_dir / name)
            result["isotherm_path"] = f"/plots/{name}"
        return result
