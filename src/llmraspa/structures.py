"""User-supplied structures: validate, store, and compute a helium void fraction with RASPA."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from .cif import parse_atoms, parse_cell
from .discovery import Candidate

log = logging.getLogger(__name__)
_NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"


def safe_name(filename: str) -> str:
    """RASPA framework names must be plain file stems (no spaces or path characters)."""
    stem = Path(filename).stem or "structure"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("._-")[:60] or "structure"


def helium_void_fraction(cif_text: str, name: str, simulate: str, raspa_dir: Path | None,
                         forcefield: str = "ExampleMOFsForceField", cycles: int = 2000) -> float | None:
    """Helium void fraction from Widom insertions of helium at 298 K (the usual RASPA recipe)."""
    cells = parse_cell(cif_text).unit_cells_for_cutoff(12.0)
    with tempfile.TemporaryDirectory(prefix="hevf_") as tmp:
        d = Path(tmp)
        (d / f"{name}.cif").write_text(cif_text)
        (d / "simulation.input").write_text(
            f"SimulationType MonteCarlo\nNumberOfCycles {cycles}\nNumberOfInitializationCycles 0\nPrintEvery {cycles}\n"
            f"Forcefield {forcefield}\nCutOff 12.0\nChargeMethod None\nUseChargesFromCIFFile no\n"
            f"RemoveAtomNumberCodeFromLabel no\n\nFramework 0\nFrameworkName {name}\n"
            f"UnitCells {' '.join(map(str, cells))}\nExternalTemperature 298.0\n\n"
            "Component 0 MoleculeName helium\n            MoleculeDefinition ExampleDefinitions\n"
            "            WidomProbability 1.0\n            CreateNumberOfMolecules 0\n"
        )
        env = os.environ.copy()
        if raspa_dir is not None:
            env["RASPA_DIR"] = str(raspa_dir)
        subprocess.run([simulate, "simulation.input"], cwd=d, env=env, capture_output=True, timeout=1800)
        outputs = list((d / "Output" / "System_0").glob("*.data"))
        if not outputs:
            return None
        m = re.search(rf"\[helium\] Average Widom Rosenbluth-weight:\s+{_NUM}", outputs[0].read_text(errors="ignore"))
        return float(m.group(1)) if m else None


class StructureStore:
    def __init__(self, root: Path):
        self.root = root

    def add(self, filename: str, cif_text: str, simulate: str, raspa_dir: Path | None) -> dict:
        cell = parse_cell(cif_text)          # raises ValueError for unusable files
        atoms = parse_atoms(cif_text)
        if not atoms:
            raise ValueError("No atoms found: the CIF needs an _atom_site loop with fractional coordinates.")
        name = safe_name(filename)
        sid = hashlib.sha256(cif_text.encode()).hexdigest()[:10]
        folder = self.root / sid
        meta_path = folder / "structure.json"
        if meta_path.exists():
            return json.loads(meta_path.read_text())
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.cif").write_text(cif_text)

        log.info("Computing helium void fraction for uploaded structure %s", name)
        vf = helium_void_fraction(cif_text, name, simulate, raspa_dir)
        meta = {"id": sid, "name": name, "filename": filename, "atoms": len(atoms),
                "elements": sorted({a.element for a in atoms}),
                "cell": asdict(cell), "void_fraction": vf}
        meta_path.write_text(json.dumps(meta, indent=2))
        return meta

    def candidate(self, sid: str) -> Candidate:
        if not re.fullmatch(r"[0-9a-f]{10}", sid or ""):
            raise KeyError(sid)
        folder = self.root / sid
        meta = json.loads((folder / "structure.json").read_text())
        return Candidate(
            name=meta["name"], database="upload", void_fraction=meta["void_fraction"], pld=None, lcd=None,
            sa_m2g=None, sa_m2cm3=None, cif=(folder / f"{meta['name']}.cif").read_text(), source="upload",
            void_fraction_source="computed by RASPA from helium Widom insertion",
        )
