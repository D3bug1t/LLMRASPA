"""Search MOFdb (mof.tech.northwestern.edu) for candidate frameworks."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Iterator

from .intent import DiscoveryFilters

log = logging.getLogger(__name__)

# Kinetic diameters (Angstrom). A framework whose pore limiting diameter is smaller than the
# adsorbate cannot take it up, so these are used as a default lower bound on pld.
KINETIC_DIAMETER = {
    "CO2": 3.3, "N2": 3.64, "O2": 3.46, "methane": 3.8, "argon": 3.4, "helium": 2.6,
    "ethane": 4.44, "propane": 4.3,
}


@dataclass
class Candidate:
    name: str
    database: str | None
    void_fraction: float | None
    pld: float | None
    lcd: float | None
    sa_m2g: float | None
    sa_m2cm3: float | None
    cif: str = field(repr=False, default="")

    def summary(self) -> dict:
        d = asdict(self)
        d.pop("cif")
        return d


def _to_candidate(mof) -> Candidate:
    return Candidate(
        name=mof.name,
        database=getattr(mof, "database", None),
        void_fraction=mof.void_fraction,
        pld=mof.pld,
        lcd=mof.lcd,
        sa_m2g=mof.surface_area_m2g,
        sa_m2cm3=mof.surface_area_m2cm3,
        cif=mof.cif or "",
    )


def _fetch(**kwargs) -> Iterator:
    from mofdb_client import fetch

    try:
        yield from fetch(**kwargs, telemetry=False)
    except RuntimeError as exc:
        # mofdb_client's generator can surface a bare StopIteration as RuntimeError at the end.
        if "StopIteration" not in str(exc):
            raise


class MofDiscovery:
    def __init__(self, max_results: int = 20):
        self.max_results = max_results

    def search(self, filters: DiscoveryFilters, molecule: str | None = None) -> list[Candidate]:
        query = filters.model_dump(exclude_none=True)
        query["limit"] = min(query.get("limit", self.max_results), self.max_results)
        if molecule in KINETIC_DIAMETER and "pld_min" not in query:
            query["pld_min"] = KINETIC_DIAMETER[molecule]
            log.info("Requiring pld >= %.2f A so %s can enter the pores", query["pld_min"], molecule)

        log.info("Searching MOFdb with %s", query)
        results = [_to_candidate(m) for m in _fetch(**query)]
        if results:
            return results

        relaxed = {k: v for k, v in query.items() if k not in {"sa_m2g_min", "sa_m2g_max", "pld_max"}}
        if relaxed != query:
            log.warning("No MOFs matched; retrying without surface-area and pld_max filters: %s", relaxed)
            results = [_to_candidate(m) for m in _fetch(**relaxed)]
        return results

    def by_name(self, name: str) -> Candidate | None:
        matches = list(_fetch(name=name, limit=10))
        exact = [m for m in matches if m.name.lower() == name.lower()]
        chosen = (exact or matches or [None])[0]
        return _to_candidate(chosen) if chosen is not None else None
