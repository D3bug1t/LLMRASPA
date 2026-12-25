"""Minimal CIF helpers: cell geometry and whether the file carries partial charges."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Cell:
    a: float
    b: float
    c: float
    alpha: float
    beta: float
    gamma: float

    def perpendicular_widths(self) -> tuple[float, float, float]:
        """Distances between opposite cell faces (Angstrom)."""
        al, be, ga = (math.radians(x) for x in (self.alpha, self.beta, self.gamma))
        volume = self.a * self.b * self.c * math.sqrt(
            1 - math.cos(al) ** 2 - math.cos(be) ** 2 - math.cos(ga) ** 2
            + 2 * math.cos(al) * math.cos(be) * math.cos(ga)
        )
        return (
            volume / (self.b * self.c * math.sin(al)),
            volume / (self.a * self.c * math.sin(be)),
            volume / (self.a * self.b * math.sin(ga)),
        )

    def unit_cells_for_cutoff(self, cutoff: float) -> list[int]:
        """Smallest supercell whose every perpendicular width exceeds twice the cutoff
        (minimum-image convention for periodic boundary conditions)."""
        return [max(1, math.ceil(2 * cutoff / w)) for w in self.perpendicular_widths()]


def _number(text: str) -> float:
    return float(re.sub(r"\(\d+\)$", "", text))  # strip CIF uncertainty, e.g. 12.345(6)


def parse_cell(cif_text: str) -> Cell:
    values = {}
    for key in ("length_a", "length_b", "length_c", "angle_alpha", "angle_beta", "angle_gamma"):
        match = re.search(rf"^\s*_cell_{key}\s+(\S+)", cif_text, re.MULTILINE)
        if not match:
            raise ValueError(f"CIF has no _cell_{key}")
        values[key] = _number(match.group(1))
    return Cell(
        values["length_a"], values["length_b"], values["length_c"],
        values["angle_alpha"], values["angle_beta"], values["angle_gamma"],
    )


def has_partial_charges(cif_text: str) -> bool:
    return re.search(r"^\s*_atom_site_charge\b", cif_text, re.MULTILINE) is not None
