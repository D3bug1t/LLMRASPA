"""End-to-end pipeline: request -> intent -> MOF candidates -> RASPA runs -> parsed results."""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from .charges import ChargeError, charged_cif
from .analysis import benchmark, convergence, matching_references, overall_convergence
from .config import Settings
from .discovery import Candidate, MofDiscovery
from .forcefield import load_forcefield
from .intent import Intent, IntentExtractor
from .llm import GeminiClient
from .parser import build_isotherm
from .plotting import plot_isotherm
from .preflight import Check, PreflightError, run_preflight, summarize
from .provenance import write_provenance
from .raspa_input import SimulationConfig, build_config, render_input
from .runner import new_job_dir, run_job
from .structures import StructureStore

log = logging.getLogger(__name__)


class WorkflowEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        llm = GeminiClient(settings.google_api_key, settings.llm_model) if settings.google_api_key else None
        self.extractor = IntentExtractor(llm)
        self.discovery = MofDiscovery()
        self.structures = StructureStore(settings.work_dir / "structures")

    # --- individual stages -------------------------------------------------

    def extract(self, query: str) -> Intent:
        return self.extractor.extract(query)

    def candidates(self, intent: Intent, structure_id: str | None = None) -> list[Candidate]:
        """MOFs to choose from: an uploaded structure, the named framework, or a database search."""
        if structure_id:
            return [self.structures.candidate(structure_id)]
        if intent.simulation.framework_name:
            named = self.discovery.by_name(intent.simulation.framework_name)
            return [named] if named else []
        return self.discovery.search(intent.discovery, molecule=intent.simulation.molecule)

    def resolve(self, name: str, structure_id: str | None = None) -> Candidate | None:
        return self.structures.candidate(structure_id) if structure_id else self.discovery.by_name(name)

    def prepare(self, intent: Intent, candidate: Candidate) -> tuple[SimulationConfig, list[Check], str]:
        """Build the RASPA configuration, the CIF RASPA will read, and the pre-flight checks."""
        cfg = build_config(intent.simulation, candidate, self.settings.raspa_share)
        run_cif = candidate.cif
        extra: list[Check] = []
        if cfg.charge_method == "eqeq":
            try:
                run_cif = charged_cif(candidate.cif, self.settings.work_dir / "charges")
            except ChargeError as exc:
                extra.append(Check("charges", "warn", "EQeq failed; falling back to RASPA's Qeq charges", str(exc)))
                cfg.charge_method = "qeq"
        checks = run_preflight(cfg, candidate, self.settings.raspa_share, intent.simulation.forcefield, run_cif)
        return cfg, extra + checks, run_cif

    def preview(self, intent: Intent, candidate: Candidate) -> dict:
        cfg, checks, _ = self.prepare(intent, candidate)
        return {"preflight": summarize(checks), "config": cfg.to_dict(),
                "input_preview": render_input(cfg.at_pressure(cfg.pressures_pa[0]))}

    def simulate(
        self, intent: Intent, candidate: Candidate, query: str = "",
        on_point_done: Callable[[dict], Any] | None = None, force: bool = False,
        on_start: Callable[[Path, SimulationConfig], Any] | None = None,
        cancel: Any = None,
    ) -> dict:
        s = self.settings
        cfg, checks, run_cif = self.prepare(intent, candidate)
        if any(c.level == "error" for c in checks) and not force:
            raise PreflightError(checks)
        job_dir = new_job_dir(s.runs_dir, candidate.name)
        started = time.time()
        if on_start is not None:
            on_start(job_dir, cfg)

        runs = run_job(cfg, run_cif, job_dir, s.simulate_executable(), s.raspa_dir, s.max_workers, on_point_done, cancel)
        for run in runs:
            run["convergence"] = convergence(run, cfg.cycles)
        isotherm = build_isotherm(runs)
        references = matching_references(candidate.references, cfg.molecule, cfg.temperature_k)
        comparison = benchmark(isotherm, references)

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
            "preflight": summarize(checks),
            "convergence": overall_convergence([r["convergence"] for r in runs]),
            "references": references,
            "benchmark": comparison,
        }
        ff = load_forcefield(s.raspa_share, cfg.forcefield)
        result.update(write_provenance(job_dir, cfg, candidate, ff, s.raspa_share, runs, {
            "query": query, "llm_model": s.llm_model if s.google_api_key else None,
            "intent": intent.model_dump(), "preflight_overridden": force and any(c.level == "error" for c in checks),
        }))
        manifest = {"query": query, "intent": intent.model_dump(), **result}
        (job_dir / "job.json").write_text(json.dumps(manifest, indent=2))
        return result

    # --- front ends --------------------------------------------------------

    def run_interactive(self, query: str, choose: Callable[[list[Candidate]], Candidate | None],
                        structure_id: str | None = None, force: bool = False) -> dict | None:
        intent = self.extract(query)
        found = self.candidates(intent, structure_id)
        if not found:
            log.error("No MOFs found for this request.")
            return None
        chosen = choose(found)
        if chosen is None:
            return None
        return self.simulate(intent, chosen, query, force=force)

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
