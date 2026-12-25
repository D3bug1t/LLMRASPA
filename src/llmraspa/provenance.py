"""Reproducibility: a methods paragraph written from the actual run, and a downloadable bundle."""

from __future__ import annotations

import hashlib
import io
import json
import platform
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .cif import parse_atoms
from .discovery import Candidate
from .forcefield import ForceField, molecule_atom_types, short_source
from .raspa_input import SimulationConfig

RASPA_CITATION = "D. Dubbeldam, S. Calero, D. E. Ellis, R. Q. Snurr, Mol. Simul. 2016, 42, 81-101."
QEQ_CITATION = "A. K. Rappé, W. A. Goddard III, J. Phys. Chem. 1991, 95, 3358-3363."
MOFDB_CITATION = "N. S. Bobbitt et al., J. Chem. Eng. Data 2023, 68, 483-498 (MOFX-DB)."
PR_CITATION = "D.-Y. Peng, D. B. Robinson, Ind. Eng. Chem. Fundam. 1976, 15, 59-64."
SKIP_DIRS = {"Movies", "VTK", "Restart"}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _label(source: str) -> str:
    return source.split()[0] if source.split() and source.split()[0].isupper() and len(source.split()[0]) > 2 else "literature"


def methods_text(cfg: SimulationConfig, candidate: Candidate, ff: ForceField, raspa_share: Path,
                 raspa_version: str | None) -> tuple[str, list[str]]:
    refs: list[str] = []

    def cite(text: str) -> int:
        if text not in refs:
            refs.append(text)
        return refs.index(text) + 1

    r_raspa = cite(RASPA_CITATION)

    # Framework parameter sources, grouped by citation (e.g. DREIDING for C/H/O, UFF for Zn).
    # Force-field files cite a source in full once and abbreviate it afterwards ("DREIDING"); group by the
    # short name and cite the fullest text.
    groups: dict[str, list[str]] = {}
    full: dict[str, str] = {}
    for el in sorted({a.element for a in parse_atoms(candidate.cif)}):
        rule = ff.match(el + "1") or ff.match(el)
        if rule and rule.source:
            key = _label(rule.source) if _label(rule.source) != "literature" else rule.source
            groups.setdefault(key, []).append(el)
            if len(rule.source) > len(full.get(key, "")):
                full[key] = rule.source
    for key in full:  # the short form may appear only on some rules; find the full one anywhere in the file
        for r in ff.rules:
            if r.source.startswith(key) and len(r.source) > len(full[key]):
                full[key] = r.source
    fw_parts = [f"{key} [{cite(full[key])}] ({', '.join(els)})" for key, els in groups.items()]

    ads_sources = []
    for t in molecule_atom_types(raspa_share, cfg.molecule_set, cfg.molecule):
        rule = next((r for r in ff.rules if r.name == t), None)
        if rule and rule.source and rule.source not in ads_sources:
            ads_sources.append(rule.source)
    ads_part = ", ".join(f"{short_source(s)} [{cite(s)}]" for s in ads_sources) or "the RASPA example definitions"

    p = sorted(cfg.pressures_pa)
    pressures = (f"{p[0] / 1e5:g} bar" if len(p) == 1 else f"{len(p)} pressures between {p[0] / 1e5:g} and {p[-1] / 1e5:g} bar")
    origin = (f"taken from MOFdb [{cite(MOFDB_CITATION)}]" if candidate.source == "MOFdb" else "supplied by the user")

    if cfg.charge_method == "eqeq":
        from .charges import EQEQ_CITATION

        elec = (f"Coulomb interactions were computed by Ewald summation (relative precision 10^-6), with framework "
                f"partial charges from the extended charge equilibration method (EQeq) [{cite(EQEQ_CITATION)}] with its "
                f"default parameters (dielectric screening 1.2, hydrogen electron affinity -2.0 eV, Ewald sums).")
    elif cfg.charge_method == "qeq":
        elec = (f"Coulomb interactions were computed by Ewald summation (relative precision 10^-6), with framework "
                f"partial charges assigned by charge equilibration (Qeq) [{cite(QEQ_CITATION)}] as implemented in RASPA.")
    elif cfg.charge_method == "cif":
        elec = "Coulomb interactions were computed by Ewald summation (relative precision 10^-6) using the framework partial charges in the CIF."
    else:
        elec = "No electrostatic interactions were included."

    moves = "translation, rotation, reinsertion and insertion/deletion" if cfg.molecule not in {"methane", "argon", "helium"} \
        else "translation, reinsertion and insertion/deletion"
    vf = (f" Excess loadings used a helium void fraction of {cfg.helium_void_fraction:.3f} ({cfg.helium_void_fraction_source})."
          if cfg.helium_void_fraction is not None else "")

    text = (
        f"Adsorption of {cfg.molecule} in {cfg.framework_name} was simulated with grand canonical Monte Carlo (GCMC) "
        f"in RASPA {raspa_version or '2'} [{r_raspa}] at {cfg.temperature_k:g} K and {pressures}. "
        f"The framework was treated as rigid, with its structure {origin}. "
        f"Lennard-Jones parameters for the framework atoms were taken from {', '.join(fw_parts) or 'the force field'}, "
        f"and {cfg.molecule} was described with the model of {ads_part}. "
        f"Unlike-pair interactions used {ff.mixing.replace('-', '–')} mixing rules; Lennard-Jones interactions were "
        f"{ff.truncation} at {cfg.cutoff_angstrom:g} Å{' with' if ff.tail_corrections else ' without'} tail corrections. "
        f"{elec} The simulation box contained {'×'.join(map(str, cfg.unit_cells))} unit cells so that every perpendicular "
        f"width exceeded twice the cutoff. Each state point used {cfg.init_cycles:,} initialization cycles followed by "
        f"{cfg.cycles:,} production cycles with {moves} moves. Gas-phase fugacities were computed with the "
        f"Peng–Robinson equation of state [{cite(PR_CITATION)}].{vf} Reported uncertainties are 95% confidence intervals "
        f"computed by RASPA from five block averages."
    )
    return text, refs


def write_provenance(job_dir: Path, cfg: SimulationConfig, candidate: Candidate, ff: ForceField,
                     raspa_share: Path, runs: list[dict], extra: dict) -> dict:
    raspa_version = next((r.get("raspa_version") for r in runs if r.get("raspa_version")), None)
    text, refs = methods_text(cfg, candidate, ff, raspa_share, raspa_version)
    methods_md = "## Methods\n\n" + text + "\n\n## References\n\n" + "\n".join(f"{i}. {r}" for i, r in enumerate(refs, 1)) + "\n"
    (job_dir / "METHODS.md").write_text(methods_md, encoding="utf-8")

    ff_dir = raspa_share / "forcefield" / cfg.forcefield
    mol_file = raspa_share / "molecules" / cfg.molecule_set / f"{cfg.molecule}.def"
    provenance = {
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "llmraspa_version": __version__,
        "raspa_version": raspa_version,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "structure": {"name": candidate.name, "source": candidate.source, "url": candidate.url,
                      "cif_sha256": _sha256(candidate.cif.encode())},
        "forcefield": {"name": cfg.forcefield,
                       "files": {f.name: _sha256(f.read_bytes()) for f in sorted(ff_dir.glob("*.def"))}},
        "molecule_definition": {"set": cfg.molecule_set, "file": mol_file.name,
                                "sha256": _sha256(mol_file.read_bytes()) if mol_file.exists() else None},
        **extra,
    }
    (job_dir / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    return {"methods": text, "references_cited": refs, "provenance": provenance}


def build_bundle(job_dir: Path, raspa_share: Path, forcefield: str, molecule_set: str, molecule: str) -> bytes:
    """Zip of everything needed to reproduce the job: inputs, CIF, outputs, force field, molecule definition."""
    buf = io.BytesIO()
    root = job_dir.name
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(job_dir.rglob("*")):
            rel = path.relative_to(job_dir)
            if path.is_file() and not SKIP_DIRS.intersection(rel.parts):
                z.write(path, f"{root}/{rel.as_posix()}")
        for f in sorted((raspa_share / "forcefield" / forcefield).glob("*.def")):
            z.write(f, f"{root}/forcefield/{forcefield}/{f.name}")
        mol = raspa_share / "molecules" / molecule_set / f"{molecule}.def"
        if mol.exists():
            z.write(mol, f"{root}/molecules/{molecule_set}/{mol.name}")
        z.writestr(f"{root}/README.txt",
                   "Each p_<pressure>/ folder holds the exact RASPA input, CIF, log and output.\n"
                   "To rerun one point: copy forcefield/ and molecules/ into $RASPA_DIR/share/raspa (or use the\n"
                   "matching RASPA install), then run `simulate simulation.input` inside that folder.\n"
                   "METHODS.md has a methods paragraph and references; provenance.json has versions and checksums.\n")
    return buf.getvalue()
