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


@dataclass(frozen=True)
class Atom:
    label: str
    element: str
    frac: tuple[float, float, float]
    charge: float | None


def _element_from_label(label: str) -> str:
    letters = re.match(r"[A-Za-z]+", label)
    if not letters:
        return label
    s = letters.group(0)
    return s[0].upper() + (s[1].lower() if len(s) > 1 and s[1].islower() else "")


def parse_atoms(cif_text: str) -> list[Atom]:
    """Read the _atom_site loop (labels, element symbols, fractional coordinates, charges)."""
    lines = cif_text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip().lower() == "loop_":
            headers, j = [], i + 1
            while j < len(lines) and lines[j].strip().startswith("_"):
                headers.append(lines[j].strip().split()[0].lower())
                j += 1
            if "_atom_site_fract_x" in headers:
                col = {h: k for k, h in enumerate(headers)}
                atoms = []
                while j < len(lines):
                    raw = lines[j].strip()
                    if not raw or raw.startswith(("_", "loop_", "#", "data_")):
                        break
                    tok = raw.split()
                    if len(tok) >= len(headers):
                        label = tok[col.get("_atom_site_label", 0)]
                        sym = tok[col["_atom_site_type_symbol"]] if "_atom_site_type_symbol" in col else _element_from_label(label)
                        frac = tuple(_number(tok[col[f"_atom_site_fract_{a}"]]) for a in "xyz")
                        charge = _number(tok[col["_atom_site_charge"]]) if "_atom_site_charge" in col else None
                        atoms.append(Atom(label, _element_from_label(sym), frac, charge))
                    j += 1
                return atoms
            i = j
        else:
            i += 1
    return []


def normalized_p1_cif(cif_text: str, name: str = "framework") -> str:
    """A plain P1 CIF (space-separated; label, type_symbol, fractional x y z in [0, 1)) with the same atom
    order. External tools such as EQeq mis-read tab-separated or unusually ordered CIFs."""
    cell = parse_cell(cif_text)
    atoms = parse_atoms(cif_text)
    lines = [
        f"data_{name}",
        f"_cell_length_a {cell.a:.6f}", f"_cell_length_b {cell.b:.6f}", f"_cell_length_c {cell.c:.6f}",
        f"_cell_angle_alpha {cell.alpha:.6f}", f"_cell_angle_beta {cell.beta:.6f}", f"_cell_angle_gamma {cell.gamma:.6f}",
        "_symmetry_space_group_name_H-M 'P 1'", "_symmetry_Int_Tables_number 1",
        "loop_", "_symmetry_equiv_pos_as_xyz", "'x, y, z'",
        "loop_", "_atom_site_label", "_atom_site_type_symbol",
        "_atom_site_fract_x", "_atom_site_fract_y", "_atom_site_fract_z",
    ]
    for i, a in enumerate(atoms, 1):
        x, y, z = (c % 1.0 for c in a.frac)
        lines.append(f"{a.element}{i} {a.element} {x:.6f} {y:.6f} {z:.6f}")
    return "\n".join(lines) + "\n"


def with_charges(cif_text: str, charges: list[float]) -> str:
    """Return the CIF with an _atom_site_charge column (replacing any existing one) in atom order."""
    lines = cif_text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].strip().lower() == "loop_":
            j = i + 1
            headers = []
            while j < len(lines) and lines[j].strip().startswith("_"):
                headers.append(lines[j].strip().split()[0].lower())
                j += 1
            if "_atom_site_fract_x" in headers:
                charge_col = headers.index("_atom_site_charge") if "_atom_site_charge" in headers else None
                header_end = j
                rows, k = [], j
                while k < len(lines):
                    raw = lines[k].strip()
                    if not raw or raw.startswith(("_", "loop_", "#", "data_")):
                        break
                    rows.append(k)
                    k += 1
                if len(rows) != len(charges):
                    raise ValueError(f"{len(charges)} charges for {len(rows)} atoms")
                for row_index, q in zip(rows, charges):
                    tok = lines[row_index].split()
                    if charge_col is not None:
                        tok[charge_col] = f"{q:.5f}"
                    else:
                        tok.append(f"{q:.5f}")
                    lines[row_index] = "  ".join(tok)
                if charge_col is None:
                    lines.insert(header_end, "_atom_site_charge")
                return "\n".join(lines) + "\n"
            i = j
        else:
            i += 1
    raise ValueError("No _atom_site loop found")


def symmetry_operation_count(cif_text: str) -> int:
    """Number of symmetry operations listed; 1 (or 0) means the CIF is already in P1."""
    lines = cif_text.splitlines()
    for i, line in enumerate(lines):
        if re.match(r"\s*_(symmetry_equiv_pos_as_xyz|space_group_symop_operation_xyz)\b", line):
            n = 0
            for nxt in lines[i + 1:]:
                s = nxt.strip()
                if not s or s.startswith(("_", "loop_", "#")):
                    break
                n += 1
            return n
    return 0


def cell_matrix(cell: Cell):
    """Rows are the lattice vectors a, b, c in Cartesian coordinates (Angstrom)."""
    import numpy as np

    al, be, ga = (math.radians(x) for x in (cell.alpha, cell.beta, cell.gamma))
    ax = [cell.a, 0.0, 0.0]
    bx = [cell.b * math.cos(ga), cell.b * math.sin(ga), 0.0]
    cx = cell.c * math.cos(be)
    cy = cell.c * (math.cos(al) - math.cos(be) * math.cos(ga)) / math.sin(ga)
    cz = math.sqrt(max(cell.c ** 2 - cx ** 2 - cy ** 2, 0.0))
    return np.array([ax, bx, [cx, cy, cz]])


def min_pair_distance(atoms: list[Atom], cell: Cell) -> tuple[float, tuple[str, str] | None]:
    """Shortest interatomic distance under periodic boundaries (minimum image, chunked)."""
    import numpy as np

    if len(atoms) < 2:
        return math.inf, None
    frac = np.array([a.frac for a in atoms]) % 1.0
    m = cell_matrix(cell)
    best, pair = math.inf, None
    for start in range(0, len(atoms), 256):
        d = frac[start:start + 256, None, :] - frac[None, :, :]
        d -= np.round(d)
        dist = np.linalg.norm(d @ m, axis=-1)
        for k in range(dist.shape[0]):
            dist[k, start + k] = np.inf  # ignore self
        idx = np.unravel_index(np.argmin(dist), dist.shape)
        if dist[idx] < best:
            best = float(dist[idx])
            pair = (atoms[start + idx[0]].label, atoms[idx[1]].label)
    return best, pair
