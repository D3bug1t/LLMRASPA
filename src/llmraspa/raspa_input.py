"""Build validated RASPA simulation.input files."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .cif import has_partial_charges, parse_cell
from .discovery import Candidate
from .intent import SimulationIntent

log = logging.getLogger(__name__)

DEFAULT_FORCEFIELD = "ExampleMOFsForceField"  # DREIDING/UFF framework + literature adsorbate models; ships with RASPA2
DEFAULT_MOLECULE_SET = "ExampleDefinitions"

# Adsorbates whose RASPA models carry partial charges (quadrupoles); these need framework charges.
CHARGED_MOLECULES = {"CO2", "N2", "O2"}

# Users often name an adsorbate model ("TraPPE") rather than a RASPA force-field folder. RASPA2 ships no
# TraPPE folder, so these map to the default; the pre-flight check tells the user which model was used.
FORCEFIELD_ALIASES = {"trappe": DEFAULT_FORCEFIELD, "trappe-ua": DEFAULT_FORCEFIELD, "uff": DEFAULT_FORCEFIELD,
                      "dreiding": DEFAULT_FORCEFIELD, "uff+trappe": DEFAULT_FORCEFIELD}

# Common names -> RASPA molecule file names (share/raspa/molecules/<set>/<name>.def)
MOLECULE_ALIASES = {
    "co2": "CO2", "carbon dioxide": "CO2",
    "ch4": "methane", "methane": "methane",
    "n2": "N2", "nitrogen": "N2",
    "o2": "O2", "oxygen": "O2",
    "ar": "argon", "argon": "argon",
    "he": "helium", "helium": "helium",
    "c2h6": "ethane", "ethane": "ethane",
    "c3h8": "propane", "propane": "propane",
}


@dataclass
class SimulationConfig:
    framework_name: str
    molecule: str = "CO2"
    temperature_k: float = 298.0
    pressures_pa: list[float] = field(default_factory=lambda: [100000.0])
    cycles: int = 25000
    init_cycles: int = 5000
    print_every: int = 0  # 0 = automatic (about 25 progress reports per run)
    forcefield: str = DEFAULT_FORCEFIELD
    molecule_set: str = DEFAULT_MOLECULE_SET
    cutoff_angstrom: float = 12.0
    unit_cells: list[int] = field(default_factory=lambda: [2, 2, 2])
    helium_void_fraction: float | None = None
    helium_void_fraction_source: str = ""
    # "cif": charges in the CIF; "eqeq": EQeq charges written into the CIF; "qeq": RASPA's own charge
    # equilibration; "none": no electrostatics
    charge_method: str = "none"

    def to_dict(self) -> dict:
        return asdict(self)

    def at_pressure(self, pressure_pa: float) -> "SimulationConfig":
        return replace(self, pressures_pa=[pressure_pa])


def resolve_molecule(name: str, raspa_share: Path, molecule_set: str) -> str:
    available = {p.stem for p in (raspa_share / "molecules" / molecule_set).glob("*.def")}
    canonical = MOLECULE_ALIASES.get(name.strip().lower(), name.strip())
    if canonical in available:
        return canonical
    by_lower = {a.lower(): a for a in available}
    if canonical.lower() in by_lower:
        return by_lower[canonical.lower()]
    raise ValueError(f"Molecule '{name}' is not defined in {molecule_set}. Available: {', '.join(sorted(available))}")


def validate_forcefield(name: str, raspa_share: Path) -> None:
    ff_dir = raspa_share / "forcefield"
    if not (ff_dir / name).is_dir():
        available = sorted(p.name for p in ff_dir.iterdir() if p.is_dir())
        raise ValueError(f"Force field '{name}' not found in {ff_dir}. Available: {', '.join(available)}")


def build_config(intent: SimulationIntent, candidate: Candidate, raspa_share: Path) -> SimulationConfig:
    """Merge the user's intent with defaults and with properties of the chosen framework."""
    cfg = SimulationConfig(framework_name=candidate.name)
    if intent.temperature_k is not None:
        cfg.temperature_k = intent.temperature_k
    if intent.pressure is not None and (pressures := intent.pressure.to_list()):
        cfg.pressures_pa = pressures
    if intent.cycles is not None:
        cfg.cycles = intent.cycles
    if intent.init_cycles is not None:
        cfg.init_cycles = intent.init_cycles
    if intent.forcefield is not None:
        cfg.forcefield = FORCEFIELD_ALIASES.get(intent.forcefield.strip().lower(), intent.forcefield)
        if cfg.forcefield != intent.forcefield:
            log.info("No force-field folder named '%s'; using %s", intent.forcefield, cfg.forcefield)
    if intent.cutoff_angstrom is not None:
        cfg.cutoff_angstrom = intent.cutoff_angstrom

    validate_forcefield(cfg.forcefield, raspa_share)
    cfg.molecule = resolve_molecule(intent.molecule or cfg.molecule, raspa_share, cfg.molecule_set)

    # Supercell large enough for the cutoff, unless the user fixed it.
    if intent.unit_cells is not None:
        cfg.unit_cells = intent.unit_cells
    else:
        cfg.unit_cells = parse_cell(candidate.cif).unit_cells_for_cutoff(cfg.cutoff_angstrom)

    # Helium void fraction is needed for excess loadings; take it from the user or from MOFdb.
    if intent.helium_void_fraction is not None:
        cfg.helium_void_fraction, cfg.helium_void_fraction_source = intent.helium_void_fraction, "from your request"
    elif candidate.void_fraction is not None:
        cfg.helium_void_fraction, cfg.helium_void_fraction_source = candidate.void_fraction, candidate.void_fraction_source
    if cfg.helium_void_fraction is None:
        log.warning("No helium void fraction known for %s: excess loadings will be unreliable.", candidate.name)

    cfg.charge_method = choose_charge_method(intent.charge_method, candidate.cif, cfg.molecule)
    return cfg


def choose_charge_method(requested: str | None, cif_text: str, molecule: str) -> str:
    """Explicit choice wins. Otherwise: CIF charges if present; for adsorbates with charged sites, EQeq
    (the hMOF database's scheme) when available, else RASPA's Qeq; for the rest, no electrostatics."""
    from .charges import eqeq_available

    if requested == "cif" and not has_partial_charges(cif_text):
        raise ValueError("You asked for CIF charges, but this CIF has no _atom_site_charge column.")
    if requested == "eqeq" and not eqeq_available():
        raise ValueError("EQeq charges need the pyeqeq package (pip install pyeqeq).")
    if requested:
        return requested
    if has_partial_charges(cif_text):
        return "cif"
    if molecule in CHARGED_MOLECULES:
        return "eqeq" if eqeq_available() else "qeq"
    return "none"


def render_input(cfg: SimulationConfig) -> str:
    lines = [
        f"SimulationType                MonteCarlo",
        f"NumberOfCycles                {cfg.cycles}",
        f"NumberOfInitializationCycles  {cfg.init_cycles}",
        f"PrintEvery                    {cfg.print_every or max(cfg.cycles // 25, 1)}",
        f"RestartFile                   no",
        "",
        f"Forcefield                    {cfg.forcefield}",
        f"CutOff                        {cfg.cutoff_angstrom}",
        f"ChargeMethod                  {'None' if cfg.charge_method == 'none' else 'Ewald'}",
        f"EwaldPrecision                1e-6",
        f"UseChargesFromCIFFile         {'yes' if cfg.charge_method in ('cif', 'eqeq') else 'no'}",
        *([f"ChargeFromChargeEquilibration yes", f"ChargeEquilibrationPeriodic   yes"] if cfg.charge_method == "qeq" else []),
        # Keep labels like "C18": stripping them to "C" collides with the force field's exact "C"
        # (a united-atom alkane carbon), silently giving framework carbons the wrong parameters.
        f"RemoveAtomNumberCodeFromLabel no",
        "",
        f"Framework 0",
        f"FrameworkName                 {cfg.framework_name}",
        f"UnitCells                     {' '.join(str(n) for n in cfg.unit_cells)}",
    ]
    if cfg.helium_void_fraction is not None:
        lines.append(f"HeliumVoidFraction            {cfg.helium_void_fraction}")
    lines += [
        f"ExternalTemperature           {cfg.temperature_k}",
        f"ExternalPressure              {' '.join(f'{p:.10g}' for p in cfg.pressures_pa)}",
        "",
        f"Component 0 MoleculeName             {cfg.molecule}",
        f"            MoleculeDefinition       {cfg.molecule_set}",
        f"            TranslationProbability   0.5",
        f"            ReinsertionProbability   0.5",
        f"            SwapProbability          1.0",
        f"            CreateNumberOfMolecules  0",
    ]
    if cfg.molecule not in {"methane", "argon", "helium"}:  # rotation is meaningless for single-site molecules
        lines.insert(-3, f"            RotationProbability      0.5")
    return "\n".join(lines) + "\n"
