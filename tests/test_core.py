"""Unit tests for the pieces that decide whether a simulation is right. No RASPA or network needed."""

from pathlib import Path

import pytest

from llmraspa.analysis import benchmark, convergence, matching_references
from llmraspa.cif import Cell, min_pair_distance, parse_atoms, parse_cell
from llmraspa.discovery import Candidate
from llmraspa.forcefield import load_forcefield, molecule_atom_types
from llmraspa.intent import PressureSpec
from llmraspa.llm import parse_json_response
from llmraspa.parser import build_isotherm, parse_output
from llmraspa.preflight import run_preflight
from llmraspa.raspa_input import SimulationConfig, render_input
from llmraspa.structures import safe_name

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def share(tmp_path):
    """A miniature RASPA share/ tree with the same structure as ExampleMOFsForceField."""
    ff = tmp_path / "forcefield" / "MiniFF"
    ff.mkdir(parents=True)
    (ff / "force_field_mixing_rules.def").write_text(
        "# general rule for shifted vs truncated\nshifted\n# general rule tailcorrections\nno\n"
        "# number of defined interactions\n6\n# type interaction\n"
        "O_     lennard-jones 48.1581 3.03315 // DREIDING S.L. Mayo et al., J. Phys. Chem. 1990, 94, 8897-8909.\n"
        "C_     lennard-jones 47.8562 3.47299 // DREIDING\n"
        "Zn_    lennard-jones 62.3992 2.46155 // UFF A.K. Rappé et al., J. Am. Chem. Soc. 1992, 114, 10024-10035.\n"
        "O_co2  lennard-jones 85.671  3.017   // A. Garcia-Sanchez et al., J. Phys. Chem. C 2009, 113, 8814-8820.\n"
        "C_co2  lennard-jones 29.933  2.745   // idem\n"
        "C      lennard-jones 0.8     6.38    // united-atom alkane carbon\n"
        "# general mixing rule for Lennard-Jones\nLorentz-Berthelot\n"
    )
    (ff / "pseudo_atoms.def").write_text("#\n0\n")
    mol = tmp_path / "molecules" / "Defs"
    mol.mkdir(parents=True)
    (mol / "CO2.def").write_text(
        "# critical constants\n304.1282\n7377300.0\n0.22394\n#Number Of Atoms\n 3\n# Number of groups\n1\n"
        "# CO2-group\nrigid\n# number of atoms\n3\n# atomic positions\n"
        "0 O_co2     0.0           0.0           1.149\n1 C_co2     0.0           0.0           0.0\n"
        "2 O_co2     0.0           0.0          -1.149\n"
    )
    return tmp_path


CIF = """data_test
_cell_length_a 13.0
_cell_length_b 13.0
_cell_length_c 13.0
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
loop_
_symmetry_equiv_pos_as_xyz
  x,y,z
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
Zn1 Zn 0.0 0.0 0.0
O2  O  0.15 0.0 0.0
C3  C  0.25 0.0 0.0
C4  C  0.25 0.08 0.0
"""


def cand(cif=CIF, **kw):
    return Candidate(name="test", database="x", void_fraction=0.7, pld=6.0, lcd=8.0, sa_m2g=None, sa_m2cm3=None, cif=cif, **kw)


# --- force-field matching: the bug that silently broke every result --------------------------------

def test_prefix_rules_match_numbered_labels(share):
    ff = load_forcefield(share, "MiniFF")
    assert ff.match("C18").name == "C_"
    assert ff.match("Zn1").name == "Zn_"
    assert ff.match("C_co2").name == "C_co2"       # later, more specific rule wins
    assert ff.match("C").name == "C"               # exact molecule-specific type


def test_idem_sources_are_resolved(share):
    ff = load_forcefield(share, "MiniFF")
    assert next(r for r in ff.rules if r.name == "C_co2").source.startswith("A. Garcia-Sanchez")


def test_preflight_flags_bare_element_labels(share):
    bad = CIF.replace("C3  C", "C  C").replace("C4  C", "C  C")
    checks = run_preflight(SimulationConfig(framework_name="test", forcefield="MiniFF", molecule_set="Defs",
                                            unit_cells=[2, 2, 2], helium_void_fraction=0.7), cand(bad), share)
    atom = next(c for c in checks if c.id == "atom_types")
    assert atom.level == "error" and "molecule-specific type 'C'" in atom.detail


def test_preflight_passes_good_structure(share):
    checks = run_preflight(SimulationConfig(framework_name="test", forcefield="MiniFF", molecule_set="Defs",
                                            unit_cells=[2, 2, 2], helium_void_fraction=0.7), cand(), share)
    assert not [c for c in checks if c.level == "error"], [c.title for c in checks if c.level == "error"]


def test_preflight_catches_small_supercell_and_overlap(share):
    overlapping = CIF.replace("C4  C  0.25 0.08 0.0", "C4  C  0.25 0.01 0.0")
    checks = run_preflight(SimulationConfig(framework_name="test", forcefield="MiniFF", molecule_set="Defs",
                                            unit_cells=[1, 1, 1], helium_void_fraction=0.7), cand(overlapping), share)
    ids = {c.id for c in checks if c.level == "error"}
    assert {"supercell", "overlap"} <= ids


def test_molecule_atom_types(share):
    assert molecule_atom_types(share, "Defs", "CO2") == ["O_co2", "C_co2"]


# --- input rendering ---------------------------------------------------------------------------

def test_render_keeps_labels_and_sets_qeq():
    text = render_input(SimulationConfig(framework_name="m", charge_method="qeq", helium_void_fraction=0.5))
    assert "RemoveAtomNumberCodeFromLabel no" in text
    assert "ChargeFromChargeEquilibration yes" in text
    assert "ChargeMethod                  Ewald" in text


def test_render_no_charges_for_methane():
    text = render_input(SimulationConfig(framework_name="m", molecule="methane", charge_method="none"))
    assert "ChargeMethod                  None" in text and "RotationProbability" not in text


# --- CIF geometry --------------------------------------------------------------------------------

def test_supercell_for_cutoff():
    assert Cell(12.76, 12.76, 12.76, 90, 90, 90).unit_cells_for_cutoff(12) == [2, 2, 2]
    assert Cell(42.78, 42.78, 42.78, 60, 90, 120).unit_cells_for_cutoff(12) == [1, 1, 1]


def test_parse_atoms_and_distance():
    atoms = parse_atoms(CIF)
    assert [a.label for a in atoms] == ["Zn1", "O2", "C3", "C4"]
    dmin, pair = min_pair_distance(atoms, parse_cell(CIF))
    assert dmin == pytest.approx(1.04, abs=1e-6) and set(pair) == {"C3", "C4"}


# --- output parsing and convergence ----------------------------------------------------------------

def test_parse_output_uses_mol_per_kg():
    r = parse_output((FIXTURES / "raspa_output_excerpt.data").read_text())
    assert r["loading_absolute_mol_kg"] == pytest.approx(1.0478330897)   # not the 7.36 molecules/box line
    assert r["loading_absolute_mol_kg_err"] == pytest.approx(0.0791768202)
    assert r["blocks"] == [7.29667, 7.10333, 7.95, 7.64, 6.80667]
    assert r["enthalpy_kj_mol"] == pytest.approx(-16.50862)
    assert r["running_avg_mol_kg"] == [[0, 0.9966706624], [1000, 1.0653722365]]
    assert r["pressure_pa"] == 100000 and r["raspa_version"] == "2.0.50" and r["finished"]


def test_convergence_classes():
    base = {"loading_absolute_mol_kg": 1.0, "blocks": [7.3, 7.1, 7.9, 7.6, 6.8]}
    assert convergence({**base, "loading_absolute_mol_kg_err": 0.05}, 10000)["status"] == "converged"
    noisy = convergence({**base, "loading_absolute_mol_kg_err": 0.2}, 2000)
    assert noisy["status"] == "noisy" and noisy["suggested_cycles"] == 8000   # error ~ 1/sqrt(cycles)
    drifting = convergence({"loading_absolute_mol_kg": 1.0, "loading_absolute_mol_kg_err": 0.05,
                            "blocks": [5.0, 5.2, 6.5, 7.8, 8.0]}, 10000)
    assert drifting["status"] == "unconverged" and drifting["drift"]
    real = [7.29667, 7.10333, 7.95, 7.64, 6.80667]            # noisy but stationary (real RASPA blocks)
    assert not convergence({"loading_absolute_mol_kg": 1.0, "loading_absolute_mol_kg_err": 0.05, "blocks": real}, 10000)["drift"]


# --- benchmarking ----------------------------------------------------------------------------------

REF = {"doi": "10.1/x", "temperature_k": 298.0, "adsorbates": ["CO2"], "adsorption_units": "mol/kg",
       "pressure_units": "bar", "raspa_input": "Forcefield CrystalGenerator\nUseChargesFromMOLFile yes",
       "points": [{"pressure": 0.1, "loadings": [1.0]}, {"pressure": 1.0, "loadings": [4.0]}]}


def test_matching_references_filters_and_converts():
    other_gas = {**REF, "adsorbates": ["N2"]}
    in_pa = {**REF, "pressure_units": "Pa", "points": [{"pressure": 50000, "loadings": [2.0]}]}
    refs = matching_references([REF, other_gas, in_pa], "CO2", 298.0)
    assert len(refs) == 2 and refs[1]["points"][0]["pressure_bar"] == pytest.approx(0.5)
    assert "CrystalGenerator" in refs[0]["method"]


def test_benchmark_interpolates():
    iso = [{"pressure_bar": 0.55, "uptake_mol_kg": 1.25}]
    b = benchmark(iso, matching_references([REF], "CO2", 298.0))
    assert b["comparisons"][0]["reference"] == pytest.approx(2.5)
    assert b["mean_abs_percent_diff"] == pytest.approx(50.0)


# --- small helpers ---------------------------------------------------------------------------------

def test_pressure_grids():
    assert PressureSpec(n_points=4, max_pa=1e5).to_list() == [25000, 50000, 75000, 100000]
    assert PressureSpec(values_pa=[1e4, 1e5]).to_list() == [1e4, 1e5]
    assert PressureSpec(n_points=3, min_pa=0, max_pa=1e5).to_list()[0] > 0
    assert PressureSpec(spacing=None, max_pa=1e5).spacing == "linear"


def test_json_and_names():
    assert parse_json_response('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_response('Here you go: {"b": 2}') == {"b": 2}
    assert safe_name("my MOF (final) v2.cif") == "my_MOF_final_v2"
    assert build_isotherm([{"pressure_pa": 1e5, "loading_absolute_mol_kg": 1.0}])[0]["pressure_bar"] == 1.0


# --- charges ---------------------------------------------------------------------------------------

def test_with_charges_adds_column_in_atom_order():
    from llmraspa.cif import with_charges

    out = with_charges(CIF, [1.2, -0.6, 0.1, -0.7])
    atoms = parse_atoms(out)
    assert [a.charge for a in atoms] == [1.2, -0.6, 0.1, -0.7]
    again = with_charges(out, [0.5, -0.5, 0.0, 0.0])          # replaces, does not duplicate
    assert out.count("_atom_site_charge") == again.count("_atom_site_charge") == 1
    with pytest.raises(ValueError):
        with_charges(CIF, [0.0])


def test_choose_charge_method(monkeypatch):
    import llmraspa.charges as ch
    from llmraspa.cif import with_charges
    from llmraspa.raspa_input import choose_charge_method

    monkeypatch.setattr(ch, "eqeq_available", lambda: True)
    assert choose_charge_method(None, CIF, "CO2") == "eqeq"
    assert choose_charge_method(None, CIF, "methane") == "none"
    assert choose_charge_method(None, with_charges(CIF, [1, -1, 0, 0]), "CO2") == "cif"
    assert choose_charge_method("qeq", CIF, "CO2") == "qeq"
    with pytest.raises(ValueError):
        choose_charge_method("cif", CIF, "CO2")
    monkeypatch.setattr(ch, "eqeq_available", lambda: False)
    assert choose_charge_method(None, CIF, "CO2") == "qeq"


def test_normalized_p1_cif_handles_tabs_and_wraps_coordinates():
    """MOFdb's hMOF CIFs are tab-separated with negative fractional coordinates; EQeq mis-read them
    (every non-metal became hydrogen), so we hand it a normalized copy with the same atom order."""
    from llmraspa.cif import normalized_p1_cif

    tabbed = CIF.replace("Zn1 Zn 0.0 0.0 0.0", "Zn1\tZn\t-1.0\t0.0\t0.0").replace("O2  O  0.15", "O2\tO\t-0.85")
    norm = normalized_p1_cif(tabbed)
    atoms = parse_atoms(norm)
    assert "\t" not in norm
    assert [a.element for a in atoms] == ["Zn", "O", "C", "C"]
    assert atoms[0].frac == (0.0, 0.0, 0.0) and atoms[1].frac[0] == pytest.approx(0.15)
