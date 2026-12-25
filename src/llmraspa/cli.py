"""Interactive command-line front end.

    llmraspa                       # REPL: type requests, pick a MOF, watch it run
    llmraspa "GCMC of CO2 ..."     # one request, then exit
"""

from __future__ import annotations

import argparse
import logging
import sys

from .config import Settings
from .discovery import Candidate
from .workflow import WorkflowEngine

BANNER = r"""
 ██╗     ██╗     ███╗   ███╗    ██████╗  █████╗ ███████╗██████╗  █████╗
 ██║     ██║     ████╗ ████║    ██╔══██╗██╔══██╗██╔════╝██╔══██╗██╔══██╗
 ██║     ██║     ██╔████╔██║    ██████╔╝███████║███████╗██████╔╝███████║
 ██║     ██║     ██║╚██╔╝██║    ██╔══██╗██╔══██║╚════██║██╔═══╝ ██╔══██║
 ███████╗███████╗██║ ╚═╝ ██║    ██║  ██║██║  ██║███████║██║     ██║  ██║
 ╚══════╝╚══════╝╚═╝     ╚═╝    ╚═╝  ╚═╝╚═╝  ╚═╝╚══════╝╚═╝     ╚═╝  ╚═╝
        Natural-language MOF discovery and RASPA GCMC simulation
"""


def _fmt(x, digits=2):
    return "-" if x is None else f"{x:.{digits}f}"


def choose_from_table(candidates: list[Candidate]) -> Candidate | None:
    print(f"\n{'#':<4}{'MOF':<28}{'VF':>7}{'PLD Å':>8}{'LCD Å':>8}{'SA m²/g':>10}")
    print("-" * 65)
    for i, c in enumerate(candidates):
        print(f"{i:<4}{c.name:<28}{_fmt(c.void_fraction, 3):>7}{_fmt(c.pld):>8}{_fmt(c.lcd):>8}{_fmt(c.sa_m2g, 0):>10}")
    if len(candidates) == 1:
        return candidates[0]
    while True:
        raw = input("\nPick a MOF by number (blank to cancel): ").strip()
        if not raw:
            return None
        if raw.isdigit() and int(raw) < len(candidates):
            return candidates[int(raw)]
        print("Not a valid number.")


def print_result(result: dict) -> None:
    cfg = result["config"]
    print(f"\n{result['framework']}: {cfg['molecule']} at {cfg['temperature_k']:g} K, "
          f"{cfg['cycles']} cycles ({cfg['init_cycles']} init), unit cells {cfg['unit_cells']}")
    print(f"{'P (bar)':>10}{'abs mol/kg':>14}{'± ':>4}{'exc mol/kg':>12}{'cm³STP/g':>11}{'ΔH kJ/mol':>11}  status")
    for r in sorted(result["runs"], key=lambda r: r["requested_pressure_pa"]):
        print(f"{r['requested_pressure_pa'] / 1e5:>10.4g}{_fmt(r.get('loading_absolute_mol_kg'), 4):>14}"
              f"{_fmt(r.get('loading_absolute_mol_kg_err'), 4):>8}{_fmt(r.get('loading_excess_mol_kg'), 4):>12}"
              f"{_fmt(r.get('loading_absolute_cm3stp_g')):>11}{_fmt(r.get('enthalpy_kj_mol')):>11}  {r['status']}")
        if r["status"] != "success" and r.get("log_tail"):
            print("    " + r["log_tail"].replace("\n", "\n    "))
    if result.get("isotherm_file"):
        print(f"\nIsotherm plot: {result['isotherm_file']}")
    print(f"All files:     {result['job_dir']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llmraspa", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("query", nargs="?", help="request to run once; omit for an interactive session")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings.from_env()
    engine = WorkflowEngine(settings)

    print(BANNER)
    print(f"  LLM: {settings.llm_model if settings.google_api_key else 'none (mock intent)'} | RASPA_DIR: {settings.raspa_dir or 'not set'}\n")

    def handle(query: str) -> None:
        try:
            result = engine.run_interactive(query, choose_from_table)
        except Exception as exc:  # report and keep the session alive
            logging.error("%s", exc)
            return
        if result:
            print_result(result)

    if args.query:
        handle(args.query)
        return 0

    while True:
        try:
            query = input("\nRequest (or 'exit'): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if query.lower() in {"exit", "quit"}:
            return 0
        if query:
            handle(query)


if __name__ == "__main__":
    sys.exit(main())
