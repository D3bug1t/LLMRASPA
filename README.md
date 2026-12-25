# LLM-RASPA

Natural-language MOF discovery and GCMC adsorption simulation.

Describe a simulation in plain English, for example

> Generate a CO2 adsorption isotherm at 298 K on a high surface area microporous MOF, 10 points up to 1 bar, 1000 production cycles after 500 initialization cycles.

and LLM-RASPA will

1. **Extract intent** with an LLM (Gemini) into a validated schema: simulation conditions plus MOF search filters. The model only extracts; derived values such as the pressure grid are computed in code.
2. **Find candidate MOFs** in [MOFdb](https://mof.tech.northwestern.edu/) by void fraction, pore diameters and surface area, skipping frameworks whose pores are narrower than the adsorbate.
3. **Check the setup before running** (pre-flight): every framework atom label maps to its element's force-field parameters, the adsorbate model exists, charges are present or assigned, the supercell satisfies the minimum-image rule for the cutoff, and no atoms overlap.
4. **Build and run RASPA** GCMC simulations, one isolated directory per pressure point, in parallel. The supercell is sized from the CIF, the helium void fraction comes from MOFdb (or is computed by RASPA for uploaded structures), and charges come from the CIF or from RASPA's charge equilibration (Qeq) for CO2/N2/O2.
5. **Judge the results**: loadings in mol/kg and cm³(STP)/g with 95% confidence intervals, heat of adsorption, a convergence verdict per point (block-average error and drift test) with a suggested cycle count, and a comparison against the published isotherm MOFdb stores for that MOF.
6. **Make it reproducible**: a methods paragraph with references generated from the run itself (force-field sources are read from the force-field files), `provenance.json` with versions and checksums, and a zip bundle with every input and output.

```
request ──► LLM intent ──► MOF search / your CIF ──► pre-flight ──► RASPA × N pressures ──► convergence + benchmark ──► methods + bundle
```

## Setup

RASPA2 runs on Linux/macOS (use WSL on Windows). The simplest install is conda-forge:

```bash
micromamba create -n raspa -c conda-forge raspa2 python=3.12
micromamba activate raspa
pip install -e .
cp .env.example .env   # then set GOOGLE_API_KEY and RASPA_DIR (the env prefix, e.g. ~/micromamba/envs/raspa)
```

Without `GOOGLE_API_KEY` the tool runs with a fixed mock intent, which is useful for testing the simulation side.

## Usage

### Desktop app (Windows)

RASPA runs in WSL; the app window runs on Windows. After the setup above (inside WSL, with `pip install -e ".[web,eqeq]"`), create the shortcuts once from PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File desktop\install_shortcuts.ps1
```

This adds **LLM-RASPA** to the Desktop and Start menu. Opening it starts the server in WSL (hidden), shows a splash screen, then opens the app in its own window (Microsoft Edge app mode). Closing the window stops the server; if a simulation is still running you can keep it going in the background or stop it. The window has a navigation pane with **New simulation**, **Jobs** (every saved run, reopenable) and **Settings** (connection status and data folder). Server output goes to `%LOCALAPPDATA%\LLM-RASPA\server.log`. The launcher uses port 8765 (`LLMRASPA_PORT`) and the WSL environment `~/micromamba/envs/raspa` (`LLMRASPA_WSL_ENV`).

### Web UI

```bash
pip install -e ".[web]"
llmraspa-web            # then open http://127.0.0.1:8000
```

Type a request (optionally upload your own CIF), check and edit the parameters the model extracted, pick a MOF, and read the pre-flight checklist and the exact RASPA input before running. Errors block the run unless you explicitly override them. Progress follows RASPA's cycle counter with a time estimate, and jobs can be cancelled. Results show the isotherm (with the published isotherm overlaid when MOFdb has one), per-point convergence badges and running-average sparklines, the methods paragraph, and downloads for the reproducibility bundle, `job.json` and the plot. Simulations queue and run one at a time.

### Command line

Interactive session (type requests, choose a MOF from the table):

```bash
llmraspa
```

One request:

```bash
llmraspa "GCMC of CO2 at 298 K and 1 bar on a high porosity MOF, 2000 cycles"
```

Your own structure, and running despite pre-flight errors:

```bash
llmraspa --cif my_mof.cif "CO2 at 298 K, 5 points up to 1 bar, 5000 cycles"
llmraspa --force "..."
```

Skip the LLM and simulate a named MOF directly:

```bash
python examples/run_isotherm.py hMOF-6 --points 5 --max-bar 1 --cycles 2000 --init 500
```

JSON backend for a web frontend (two-step: get candidates, then run the selected one):

```bash
python -m llmraspa.backend "<request>"                    # -> {"status": "awaiting_selection", "candidates": [...], "state": {...}}
python -m llmraspa.backend "<request>" "<base64(state + selected_mof)>"
```

Each run writes `runs/<timestamp>_<mof>_<id>/` containing one folder per pressure (input, CIF, RASPA output, log), `job.json` (request, intent, configuration, pre-flight, results, convergence, benchmark), `METHODS.md`, `provenance.json`, and `isotherm.png`.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests cover force-field label matching (including the bare-`C` label collision that once gave every framework carbon alkane parameters), pre-flight checks, output parsing, convergence and drift detection, benchmarking, and pressure grids. They need neither RASPA nor network access.

## Layout

```
src/llmraspa/
  intent.py       LLM prompt, Pydantic schemas, pressure-grid computation
  llm.py          Gemini client wrapper (JSON output)
  discovery.py    MOFdb search
  cif.py          CIF cell and atoms, supercell size, overlap detection
  forcefield.py   reads RASPA force-field files and reproduces RASPA's label matching
  preflight.py    setup checks run before every simulation
  raspa_input.py  defaults, charge-method choice, input rendering
  runner.py       parallel RASPA execution, live progress, cancellation
  parser.py       RASPA output parsing (loadings, blocks, running averages), isotherm assembly
  analysis.py     convergence verdicts, published-isotherm matching and comparison
  provenance.py   methods paragraph, provenance.json, reproducibility bundle
  structures.py   uploaded CIFs and their helium void fraction
  plotting.py     isotherm plot
  workflow.py     the pipeline (CLI and API front ends share it)
  cli.py, backend.py
  web/            FastAPI app + static page (vanilla JS, no build step)
examples/
```

## Defaults and caveats

- Force field `ExampleMOFsForceField` and molecule set `ExampleDefinitions`, both shipped with RASPA2: DREIDING for most framework atoms, UFF for metals, and literature adsorbate models (CO2: Garcia-Sanchez et al. 2009, not TraPPE; RASPA2 ships no TraPPE folder). The pre-flight check and the methods paragraph name the models actually used.
- Framework atom labels are kept as written in the CIF (`RemoveAtomNumberCodeFromLabel no`). Stripping them turns `C12` into `C`, which this force field defines as a united-atom alkane carbon.
- MOFdb hypothetical MOFs (hMOF) carry no partial charges; for CO2/N2/O2 the tool assigns them with RASPA's Qeq, which is approximate. Expect differences of tens of percent from published values computed with other charge schemes; the benchmark panel shows the gap and the reference's method.
- Default run length is 25,000 cycles after 5,000 initialization cycles. The convergence check tells you when shorter runs are not enough.
