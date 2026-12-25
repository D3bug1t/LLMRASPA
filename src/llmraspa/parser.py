"""Parse RASPA output files (Output/System_0/*.data) into plain dictionaries."""

from __future__ import annotations

import re
from pathlib import Path

_NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"


def _first(pattern: str, text: str, flags: int = 0) -> re.Match | None:
    return re.search(pattern, text, flags)


def _loading(text: str, kind: str, unit: str) -> tuple[float | None, float | None]:
    m = _first(rf"Average loading {kind}\s+\[{re.escape(unit)}\]\s+{_NUM}\s+\+/-\s+{_NUM}", text)
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)


def parse_output(text: str) -> dict:
    """Extract the quantities that matter for an adsorption run.

    Loadings are reported per kg of framework (mol/kg) and in cm3(STP)/g, which are the units
    used in the literature; RASPA also prints a unitless 'molecules per simulation box' line that
    must not be confused with these.
    """
    result: dict = {}

    if m := _first(r"^Framework name:\s+(\S+)", text, re.MULTILINE):
        result["framework"] = m.group(1)
    if m := _first(r"Component 0 \[(\S+)\]", text):
        result["molecule"] = m.group(1)
    if m := _first(rf"External temperature:\s+{_NUM}", text):
        result["temperature_k"] = float(m.group(1))
    if m := _first(rf"External Pressure:\s+{_NUM}", text):
        result["pressure_pa"] = float(m.group(1))
    if m := _first(rf"Helium void fraction:\s+{_NUM}", text):
        result["helium_void_fraction"] = float(m.group(1))
    cells = re.findall(r"Number of unitcells \[[abc]\]:\s+(\d+)", text)
    if len(cells) >= 3:
        result["unit_cells"] = [int(c) for c in cells[:3]]
    if m := _first(r"Number of cycles:\s*(\d+)", text):
        result["cycles"] = int(m.group(1))
    if m := _first(r"Number of initializing cycles:\s*(\d+)", text):
        result["init_cycles"] = int(m.group(1))

    for kind in ("absolute", "excess"):
        value, err = _loading(text, kind, "mol/kg framework")
        result[f"loading_{kind}_mol_kg"] = value
        result[f"loading_{kind}_mol_kg_err"] = err
        value, _ = _loading(text, kind, "cm^3 (STP)/gr framework")
        result[f"loading_{kind}_cm3stp_g"] = value

    enthalpy = _first(
        rf"Enthalpy of adsorption:.*?{_NUM}\s+\+/-\s+{_NUM}\s+\[KJ/MOL\]", text, re.DOTALL
    )
    result["enthalpy_kj_mol"] = float(enthalpy.group(1)) if enthalpy else None
    result["enthalpy_kj_mol_err"] = float(enthalpy.group(2)) if enthalpy else None

    # Block averages of the absolute loading (molecules per box), component 0: used for convergence.
    section = text.split("Number of molecules:", 1)[1] if "Number of molecules:" in text else ""
    section = section.split("Average loading absolute", 1)[0]
    result["blocks"] = [float(b) for b in re.findall(rf"Block\[\s*\d+\]\s+{_NUM}", section)]

    # Running average of the absolute loading (mol/kg) at each progress report.
    running = []
    for m in re.finditer(
        rf"Current cycle:\s+(\d+) out of \d+.*?absolute adsorption:\s+{_NUM} \(avg\.\s+{_NUM}\) \[mol/uc\],\s+{_NUM} \(avg\.\s+{_NUM}\) \[mol/kg\]",
        text, re.DOTALL,
    ):
        running.append([int(m.group(1)), float(m.group(5))])
    result["running_avg_mol_kg"] = running

    if m := _first(r"^RASPA (\S+)", text, re.MULTILINE):
        result["raspa_version"] = m.group(1)
    result["finished"] = "Simulation finished" in text
    return result


def find_output_file(run_dir: Path) -> Path | None:
    files = sorted((run_dir / "Output" / "System_0").glob("*.data"))
    return files[0] if files else None


def parse_run_dir(run_dir: Path) -> dict:
    out = find_output_file(run_dir)
    if out is None:
        return {"finished": False, "error": "no RASPA output file", "run_dir": str(run_dir)}
    parsed = parse_output(out.read_text(errors="ignore"))
    parsed["output_file"] = str(out)
    return parsed


def build_isotherm(runs: list[dict]) -> list[dict]:
    points = [
        {
            "pressure_pa": r["pressure_pa"],
            "pressure_bar": r["pressure_pa"] / 1e5,
            "uptake_mol_kg": r["loading_absolute_mol_kg"],
            "uptake_err": r.get("loading_absolute_mol_kg_err"),
        }
        for r in runs
        if r.get("pressure_pa") is not None and r.get("loading_absolute_mol_kg") is not None
    ]
    return sorted(points, key=lambda p: p["pressure_pa"])
