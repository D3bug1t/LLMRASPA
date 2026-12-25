"""Pre-flight checks: catch setup mistakes before spending CPU hours on a wrong simulation."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from .cif import min_pair_distance, parse_atoms, parse_cell, symmetry_operation_count
from .discovery import KINETIC_DIAMETER, Candidate
from .forcefield import load_forcefield, molecule_atom_types, short_source
from .raspa_input import CHARGED_MOLECULES, SimulationConfig


@dataclass
class Check:
    id: str
    level: str      # ok | info | warn | error
    title: str
    detail: str = ""


class PreflightError(RuntimeError):
    def __init__(self, checks: list[Check]):
        self.checks = checks
        errors = [c for c in checks if c.level == "error"]
        super().__init__("Pre-flight check failed: " + "; ".join(c.title for c in errors))


def run_preflight(cfg: SimulationConfig, candidate: Candidate, raspa_share: Path,
                  requested_forcefield: str | None = None, run_cif: str | None = None) -> list[Check]:
    """run_cif: the CIF RASPA will actually read (e.g. with EQeq charges added); defaults to the candidate's."""
    checks: list[Check] = []
    add = lambda *a: checks.append(Check(*a))  # noqa: E731

    # --- structure -------------------------------------------------------------------------
    try:
        cell = parse_cell(candidate.cif)
        atoms = parse_atoms(candidate.cif)
    except ValueError as exc:
        add("structure", "error", "Could not read the CIF", str(exc))
        return checks
    if not atoms:
        add("structure", "error", "No atoms found in the CIF", "Expected an _atom_site loop with fractional coordinates.")
        return checks
    nsym = symmetry_operation_count(candidate.cif)
    elements = sorted({a.element for a in atoms})
    add("structure", "ok", f"{len(atoms)} atoms in the unit cell ({', '.join(elements)})",
        f"Cell {cell.a:.2f} × {cell.b:.2f} × {cell.c:.2f} Å, angles {cell.alpha:.1f}°, {cell.beta:.1f}°, {cell.gamma:.1f}°.")
    if nsym > 1:
        add("symmetry", "info", f"CIF uses {nsym} symmetry operations",
            "RASPA expands the asymmetric unit itself; the overlap check below only covers the listed atoms.")

    # --- framework atom types ------------------------------------------------------------------
    ff = load_forcefield(raspa_share, cfg.forcefield)
    by_label = {}
    for a in atoms:
        by_label.setdefault(a.label, a)
    problems, per_element = [], defaultdict(set)
    for label, atom in by_label.items():
        rule = ff.match(label)
        if rule is None:
            problems.append(f"{label} ({atom.element}): no parameters in {cfg.forcefield}")
        elif rule.element is None:
            problems.append(f"{label} ({atom.element}) matches the molecule-specific type '{rule.name}' "
                            f"(ε={rule.params[0] if rule.params else '?'} K), not a framework type")
        elif rule.element != atom.element:
            problems.append(f"{label} ({atom.element}) picks up parameters for {rule.element} via rule '{rule.name}'")
        else:
            eps_sig = f"ε={rule.params[0]:g} K, σ={rule.params[1]:g} Å" if len(rule.params) >= 2 else rule.kind
            per_element[atom.element].add(f"{short_source(rule.source)} ({eps_sig})")
    summary = "; ".join(f"{el}: {', '.join(sorted(v))}" for el, v in sorted(per_element.items()))
    if problems:
        shown = problems[:6] + ([f"…and {len(problems) - 6} more"] if len(problems) > 6 else [])
        add("atom_types", "error", f"{len(problems)} framework atom label(s) get wrong or no parameters",
            "\n".join(shown))
    else:
        add("atom_types", "ok", f"Every framework atom maps to its element's {cfg.forcefield} parameters", summary)

    # --- adsorbate model -----------------------------------------------------------------------
    try:
        types = molecule_atom_types(raspa_share, cfg.molecule_set, cfg.molecule)
    except OSError:
        types = []
    missing = [t for t in types if not any(r.name == t for r in ff.rules)]
    sources = sorted({short_source(r.source) for t in types for r in ff.rules if r.name == t})
    if missing:
        add("adsorbate", "error", f"{cfg.molecule} atom types missing from {cfg.forcefield}", ", ".join(missing))
    else:
        add("adsorbate", "ok", f"{cfg.molecule} model: {', '.join(sources) or 'see force field'}",
            f"Pseudo-atoms {', '.join(types)} from {cfg.molecule_set}.")
    if requested_forcefield and requested_forcefield.strip().lower().startswith("trappe") and "TraPPE" not in " ".join(sources):
        add("model_request", "warn", f"You asked for TraPPE; this run uses {', '.join(sources) or 'another model'} for {cfg.molecule}",
            "RASPA2 does not ship a TraPPE force-field folder. Results will be close to, but not identical with, TraPPE.")

    # --- charges ---------------------------------------------------------------------------
    if cfg.charge_method in ("cif", "eqeq"):
        charged = parse_atoms(run_cif) if run_cif else atoms
        qs = [a.charge or 0.0 for a in charged]
        net = sum(qs)
        level = "ok" if abs(net) < 0.01 else ("warn" if nsym <= 1 else "info")
        label = "EQeq charges (Wilmer et al. 2012, hMOF database scheme)" if cfg.charge_method == "eqeq" else "Framework charges from the CIF"
        by_el = defaultdict(list)
        for a, q in zip(charged, qs):
            by_el[a.element].append(q)
        ranges = "; ".join(f"{el}: {min(v):+.2f}…{max(v):+.2f}" for el, v in sorted(by_el.items()))
        add("charges", level, label + ("" if level == "ok" else f" (net charge {net:+.3f} e)"),
            ("A non-neutral cell distorts Ewald electrostatics. " if level == "warn" else "") + f"Charge ranges: {ranges}.")
        if qs and max(abs(q) for q in qs) > 3.0:
            add("charge_values", "warn", f"Unusually large partial charge ({max(qs, key=abs):+.2f} e)",
                "Check the structure (missing atoms or wrong oxidation states distort charge equilibration).")
    elif cfg.charge_method == "qeq":
        add("charges", "info", "Charges from RASPA's charge equilibration (Qeq)",
            "Qeq tends to give smaller charges than EQeq or DFT-derived schemes (DDEC, REPEAT); CO2 uptake may be underestimated.")
    elif cfg.molecule in CHARGED_MOLECULES:
        add("charges", "warn", "Framework electrostatics are off", f"{cfg.molecule} interacts electrostatically; uptake will be underestimated.")
    else:
        add("charges", "ok", f"No electrostatics needed for {cfg.molecule}")

    # --- supercell vs cutoff ---------------------------------------------------------------
    widths = [w * n for w, n in zip(cell.perpendicular_widths(), cfg.unit_cells)]
    if min(widths) < 2 * cfg.cutoff_angstrom - 1e-6:
        add("supercell", "error", f"Supercell {cfg.unit_cells} is too small for a {cfg.cutoff_angstrom} Å cutoff",
            f"Perpendicular widths {', '.join(f'{w:.1f}' for w in widths)} Å must all exceed {2 * cfg.cutoff_angstrom:.1f} Å.")
    else:
        add("supercell", "ok", f"Supercell {'×'.join(map(str, cfg.unit_cells))} satisfies the minimum-image rule",
            f"Widths {', '.join(f'{w:.1f}' for w in widths)} Å ≥ 2 × cutoff ({2 * cfg.cutoff_angstrom:.0f} Å).")

    # --- overlapping atoms -----------------------------------------------------------------
    if len(atoms) <= 6000:
        dmin, pair = min_pair_distance(atoms, cell)
        if dmin < 0.5:
            add("overlap", "error", f"Overlapping atoms: {pair[0]}–{pair[1]} only {dmin:.2f} Å apart",
                "Usually duplicated atoms or unresolved disorder in the CIF. Clean the structure first.")
        elif dmin < 0.85:
            add("overlap", "warn", f"Very short contact {pair[0]}–{pair[1]} = {dmin:.2f} Å", "Check for disorder or missing symmetry handling.")
        else:
            add("overlap", "ok", f"No overlapping atoms (closest pair {dmin:.2f} Å)")

    # --- pores and void fraction -------------------------------------------------------------
    kd = KINETIC_DIAMETER.get(cfg.molecule)
    if candidate.pld is not None and kd is not None and candidate.pld < kd:
        add("pores", "warn", f"Pore limiting diameter {candidate.pld:.2f} Å < {cfg.molecule} size ({kd} Å)",
            "GCMC will still insert molecules into inaccessible cages unless they are blocked; uptake may be overestimated.")
    if cfg.helium_void_fraction is None:
        add("void_fraction", "warn", "Helium void fraction unknown", "Excess loadings will be wrong; absolute loadings are unaffected.")
    else:
        add("void_fraction", "ok", f"Helium void fraction {cfg.helium_void_fraction:.3f} ({cfg.helium_void_fraction_source})")

    # --- run length ------------------------------------------------------------------------
    if cfg.init_cycles < 1000:
        add("equilibration", "warn", f"Only {cfg.init_cycles} initialization cycles", "Use ≥ 1,000 (more for strongly adsorbing systems) so averages start after equilibrium.")
    if cfg.cycles < 5000:
        add("length", "warn", f"Short production run ({cfg.cycles:,} cycles)", "Fine for a quick look; use 10,000+ cycles for reportable numbers.")
    return checks


def summarize(checks: list[Check]) -> dict:
    return {"errors": sum(c.level == "error" for c in checks), "warnings": sum(c.level == "warn" for c in checks),
            "checks": [asdict(c) for c in checks]}
