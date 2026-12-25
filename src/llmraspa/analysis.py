"""Post-run analysis: is each point converged, and how does the isotherm compare with published data?"""

from __future__ import annotations

import math
import re
import statistics

# RASPA reports a 95 % confidence interval (Student t, five blocks). Converged = CI within ±10 % of the mean.
TARGET_REL_ERROR = 0.10
NOISY_REL_ERROR = 0.25

FORMULA = {"CO2": "CO2", "methane": "CH4", "N2": "N2", "O2": "O2", "argon": "Ar", "helium": "He",
           "ethane": "C2H6", "propane": "C3H8"}
PRESSURE_TO_BAR = {"bar": 1.0, "pa": 1e-5, "kpa": 1e-2, "mpa": 10.0, "atm": 1.01325, "torr": 1.01325 / 760}
LOADING_TO_MOL_KG = {"mol/kg": 1.0, "mmol/g": 1.0}


# Two-sided 95 % Student t critical values by degrees of freedom (n_blocks - 2 for a slope).
_T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31}


def _drifts(blocks: list[float]) -> bool:
    """Significant linear trend across block averages (t-test on the slope) that also moves the
    average by more than 5 %. A trending block series means production started before equilibrium."""
    n = len(blocks)
    if n < 4:
        return False
    xs = [i - (n - 1) / 2 for i in range(n)]
    mean = statistics.mean(blocks)
    sxx = sum(x * x for x in xs)
    slope = sum(x * (y - mean) for x, y in zip(xs, blocks)) / sxx
    resid = sum((y - mean - slope * x) ** 2 for x, y in zip(xs, blocks))
    se = math.sqrt(resid / (n - 2) / sxx) if resid > 0 else 0.0
    t = abs(slope) / se if se > 0 else math.inf
    change = abs(slope) * (n - 1) / max(abs(mean), 1e-12)
    return t > _T95.get(n - 2, 2.3) and change > 0.05


def convergence(run: dict, cycles: int) -> dict:
    """Classify one pressure point from its RASPA block averages.

    - relative error: half-width of RASPA's 95 % confidence interval / mean absolute loading
    - drift: a statistically significant trend across the block averages (see _drifts)
    """
    mean = run.get("loading_absolute_mol_kg")
    err = run.get("loading_absolute_mol_kg_err")
    blocks = run.get("blocks") or []
    if mean is None or err is None:
        return {"status": "unknown", "message": "No averages found in the RASPA output."}

    rel = err / mean if mean > 0 else math.inf
    drift = _drifts(blocks)
    low_loading = bool(blocks) and statistics.mean(blocks) < 1.0  # < 1 molecule in the box on average

    if drift:
        status, message = "unconverged", "Block averages drift: the system was still equilibrating. Add initialization cycles."
    elif rel <= TARGET_REL_ERROR:
        status, message = "converged", f"95% CI ±{rel:.1%} of the mean."
    elif rel <= NOISY_REL_ERROR:
        status, message = "noisy", f"95% CI ±{rel:.1%} of the mean (target ±{TARGET_REL_ERROR:.0%})."
    else:
        status, message = "unconverged", f"95% CI ±{rel:.0%} of the mean (target ±{TARGET_REL_ERROR:.0%})."
    if low_loading and status != "converged":
        message += " Very low loading (< 1 molecule per box), so relative errors are inflated; a larger supercell helps."

    suggested = None
    if status != "converged" and math.isfinite(rel) and not drift:
        # Statistical error falls as 1/sqrt(cycles).
        suggested = int(math.ceil(cycles * (rel / TARGET_REL_ERROR) ** 2 / 1000.0) * 1000)
    return {"status": status, "relative_error": rel if math.isfinite(rel) else None, "drift": drift,
            "suggested_cycles": suggested, "message": message}


def overall_convergence(per_point: list[dict]) -> dict:
    order = ["unconverged", "noisy", "unknown", "converged"]
    worst = min((p["status"] for p in per_point), key=order.index, default="unknown")
    suggestions = [p["suggested_cycles"] for p in per_point if p.get("suggested_cycles")]
    return {"status": worst, "suggested_cycles": max(suggestions) if suggestions else None,
            "counts": {s: sum(p["status"] == s for p in per_point) for s in order}}


def _reference_method(raspa_input: str | None) -> str:
    if not raspa_input:
        return ""
    ff = re.search(r"^\s*Forcefield\s+(\S+)", raspa_input, re.MULTILINE)
    charges = "charges from the structure file" if re.search(r"UseChargesFrom\w+File\s+yes", raspa_input) else (
        "no framework charges" if re.search(r"ChargeMethod\s+none", raspa_input, re.IGNORECASE) else "")
    parts = [f"force field {ff.group(1)}" if ff else "", charges]
    return ", ".join(p for p in parts if p)


def matching_references(references: list[dict], molecule: str, temperature_k: float) -> list[dict]:
    """Published single-component isotherms for this adsorbate at (about) this temperature, in bar and mol/kg."""
    formula = FORMULA.get(molecule, molecule)
    out = []
    for ref in references:
        if ref.get("adsorbates") != [formula] or ref.get("temperature_k") is None:
            continue
        if abs(ref["temperature_k"] - temperature_k) > 1.0:
            continue
        p_scale = PRESSURE_TO_BAR.get((ref.get("pressure_units") or "").lower())
        q_scale = LOADING_TO_MOL_KG.get((ref.get("adsorption_units") or "").lower())
        if p_scale is None or q_scale is None:
            continue
        points = sorted(
            ({"pressure_bar": p["pressure"] * p_scale, "uptake_mol_kg": p["loadings"][0] * q_scale}
             for p in ref["points"] if p.get("pressure") is not None and p.get("loadings")),
            key=lambda x: x["pressure_bar"],
        )
        if points:
            out.append({"doi": ref.get("doi"), "temperature_k": ref["temperature_k"], "points": points,
                        "method": _reference_method(ref.get("raspa_input"))})
    return out


def _interpolate(points: list[dict], p: float) -> float | None:
    for a, b in zip(points, points[1:]):
        if a["pressure_bar"] <= p <= b["pressure_bar"]:
            t = (p - a["pressure_bar"]) / (b["pressure_bar"] - a["pressure_bar"] or 1)
            return a["uptake_mol_kg"] + t * (b["uptake_mol_kg"] - a["uptake_mol_kg"])
    return None


def benchmark(isotherm: list[dict], references: list[dict]) -> dict | None:
    """Compare our isotherm with the first matching published one (interpolated at our pressures)."""
    if not references:
        return None
    ref = references[0]
    comparisons = []
    for pt in isotherm:
        r = _interpolate(ref["points"], pt["pressure_bar"])
        if r is None and any(abs(x["pressure_bar"] - pt["pressure_bar"]) < 1e-9 for x in ref["points"]):
            r = next(x["uptake_mol_kg"] for x in ref["points"] if abs(x["pressure_bar"] - pt["pressure_bar"]) < 1e-9)
        if r:
            comparisons.append({"pressure_bar": pt["pressure_bar"], "ours": pt["uptake_mol_kg"], "reference": r,
                                "percent_diff": 100.0 * (pt["uptake_mol_kg"] - r) / r})
    mean_abs = statistics.mean(abs(c["percent_diff"]) for c in comparisons) if comparisons else None
    return {"reference": ref, "comparisons": comparisons, "mean_abs_percent_diff": mean_abs,
            "other_references": len(references) - 1}
