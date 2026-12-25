"""Read RASPA force-field files and reproduce how RASPA assigns parameters to atom labels.

RASPA matches an atom label against the rule names in force_field_mixing_rules.def. A rule ending
in "_" (e.g. "C_") matches any label starting with the part before the underscore; a rule without
one must match exactly. Rules are applied in file order, so later (more specific) matches win.
That is why the file says "define shortest matches first".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Rule:
    name: str
    kind: str              # lennard-jones, none, ...
    params: tuple[float, ...]
    source: str            # citation from the trailing // comment, "idem" resolved

    @property
    def is_prefix(self) -> bool:
        return self.name.endswith("_")

    def matches(self, label: str) -> bool:
        return label.startswith(self.name[:-1]) if self.is_prefix else label == self.name

    @property
    def element(self) -> str | None:
        """Element a framework rule is meant for ("Zn_" -> "Zn"); None for molecule-specific types."""
        return self.name[:-1] if self.is_prefix else None


@dataclass(frozen=True)
class ForceField:
    name: str
    mixing: str            # Lorentz-Berthelot, ...
    truncation: str        # shifted / truncated
    tail_corrections: bool
    rules: tuple[Rule, ...]

    def match(self, label: str) -> Rule | None:
        found = None
        for rule in self.rules:
            if rule.matches(label):
                found = rule
        return found


def _strip(line: str) -> tuple[str, str]:
    body, _, comment = line.partition("//")
    return body.strip(), comment.strip()


@lru_cache(maxsize=16)
def load_forcefield(raspa_share: Path, name: str) -> ForceField:
    path = raspa_share / "forcefield" / name / "force_field_mixing_rules.def"
    lines = [l.rstrip("\n") for l in path.read_text(errors="ignore").splitlines()]
    data = [l for l in lines if l.strip() and not l.lstrip().startswith("#")]
    truncation = data[0].split()[0]
    tail = data[1].split()[0].lower() == "yes"
    count = int(data[2].split()[0])
    rules, last_source = [], ""
    for raw in data[3:3 + count]:
        body, comment = _strip(raw)
        parts = body.split()
        params = tuple(float(p) for p in parts[2:] if re.fullmatch(r"-?[\d.]+(?:[eE][-+]?\d+)?", p))
        source = last_source if comment.lower().startswith("idem") else comment
        if comment and not comment.lower().startswith("idem"):
            last_source = comment
        rules.append(Rule(parts[0], parts[1].lower(), params, source))
    mixing = data[3 + count].split()[0] if len(data) > 3 + count else "Lorentz-Berthelot"
    return ForceField(name, mixing, truncation, tail, tuple(rules))


def molecule_atom_types(raspa_share: Path, molecule_set: str, molecule: str) -> list[str]:
    """Pseudo-atom names used by a molecule definition (e.g. CO2 -> ['O_co2', 'C_co2'])."""
    text = (raspa_share / "molecules" / molecule_set / f"{molecule}.def").read_text(errors="ignore")
    types = []
    for line in text.splitlines():
        m = re.match(r"\s*\d+\s+([A-Za-z][\w]*)\s+-?[\d.]+\s+-?[\d.]+\s+-?[\d.]+", line)
        if m and m.group(1) not in types:
            types.append(m.group(1))
    return types


def short_source(source: str) -> str:
    """'DREIDING S.L. Mayo et al., J. Phys. Chem. 1990, ...' -> 'DREIDING'; else first author."""
    if not source:
        return "unknown"
    first = source.split()[0]
    if first.isupper() and len(first) > 2:
        return first
    return source.split(",")[0]
