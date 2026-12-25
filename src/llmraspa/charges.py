"""Framework partial charges from the Extended Charge Equilibration method (EQeq).

EQeq (Wilmer, Kim & Snurr, J. Phys. Chem. Lett. 2012) is the scheme used for the hypothetical MOF
(hMOF) database, so it is the right choice when comparing with published hMOF adsorption data.
We call the reference implementation (pyeqeq, from lsmo-epfl/EQeq) with the paper's default
parameters and write the charges into the CIF that RASPA reads.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from .cif import normalized_p1_cif, parse_atoms, symmetry_operation_count, with_charges

log = logging.getLogger(__name__)
EQEQ_CITATION = "C. E. Wilmer, K. C. Kim, R. Q. Snurr, J. Phys. Chem. Lett. 2012, 3, 2506-2511 (EQeq)."
EQEQ_PARAMETERS = {"dielectric_screening": 1.2, "h_electron_affinity": -2.0, "method": "ewald"}


def _eqeq_module():
    """The compiled EQeq extension shipped by pyeqeq. Imported directly because pyeqeq's own
    wrapper imports pkg_resources, which current setuptools no longer provides."""
    import importlib
    import importlib.util

    module = importlib.import_module("pyeqeq_eqeq")
    spec = importlib.util.find_spec("pyeqeq")
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("pyeqeq data files not found")
    data = Path(list(spec.submodule_search_locations)[0]) / "data"
    return module, data / "ionizationdata.dat", data / "chargecenters.dat"


def eqeq_available() -> bool:
    try:
        _eqeq_module()
    except ImportError:
        return False
    return True


class ChargeError(RuntimeError):
    pass


def eqeq_charges(cif_text: str, cache_dir: Path | None = None) -> list[float]:
    """EQeq charges in CIF atom order (P1 structures). Cached by CIF content."""
    key = "v2-" + hashlib.sha256(cif_text.encode()).hexdigest()[:16]
    cache = cache_dir / f"{key}.json" if cache_dir else None
    if cache and cache.exists():
        return json.loads(cache.read_text())

    if symmetry_operation_count(cif_text) > 1:
        raise ChargeError("EQeq here needs a P1 CIF (one symmetry operation); expand the symmetry first.")
    try:
        module, ionization, centers = _eqeq_module()
    except ImportError as exc:
        raise ChargeError("pyeqeq is not installed (pip install pyeqeq)") from exc

    p = EQEQ_PARAMETERS
    # Same arguments and defaults as pyeqeq.run_on_cif: precision 3, 2 real/reciprocal cells, eta 50.
    # EQeq's CIF reader mis-identifies elements in tab-separated files (every non-metal became hydrogen
    # for MOFdb's hMOF CIFs), so feed it a normalized copy; the atom order is unchanged.
    raw = module.run(normalized_p1_cif(cif_text), "json", p["dielectric_screening"], p["h_electron_affinity"], 3, p["method"],
                     2, 2, 50.0, str(ionization), str(centers))
    charges = json.loads(raw)
    n_atoms = len(parse_atoms(cif_text))
    if len(charges) != n_atoms:
        raise ChargeError(f"EQeq returned {len(charges)} charges for {n_atoms} atoms")
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(charges))
    return charges


def charged_cif(cif_text: str, cache_dir: Path | None = None) -> str:
    return with_charges(cif_text, eqeq_charges(cif_text, cache_dir))
