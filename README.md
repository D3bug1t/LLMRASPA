# LLM-RASPA

Natural-language MOF discovery and GCMC adsorption simulation.

Describe a simulation in plain English, for example

> Generate a CO2 adsorption isotherm at 298 K on a high surface area microporous MOF, 10 points up to 1 bar, 1000 production cycles after 500 initialization cycles.

and LLM-RASPA will

1. **Extract intent** with an LLM (Gemini) into a validated schema: simulation conditions plus MOF search filters. The model only extracts; derived values such as the pressure grid are computed in code.
2. **Find candidate MOFs** in [MOFdb](https://mof.tech.northwestern.edu/) by void fraction, pore diameters and surface area, skipping frameworks whose pores are narrower than the adsorbate.
3. **Build and run RASPA** GCMC simulations, one isolated directory per pressure point, in parallel. The supercell is sized from the CIF for the cutoff, the helium void fraction comes from MOFdb, and CIF partial charges are used when present.
4. **Parse the results** (absolute/excess loading in mol/kg and cm³(STP)/g, heat of adsorption) and plot the isotherm.

```
request ──► LLM intent ──► MOFdb search ──► pick MOF ──► RASPA × N pressures ──► parse ──► isotherm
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

### Web UI

```bash
pip install -e ".[web]"
llmraspa-web            # then open http://127.0.0.1:8000
```

Type a request, check (and edit) the parameters the model extracted, pick a MOF from the candidate table, and watch the pressure points finish. Results show as an interactive isotherm chart (or summary tiles for a single pressure) with a table view, plus downloads for `job.json` and the plot. Simulations queue and run one at a time.

### Command line

Interactive session (type requests, choose a MOF from the table):

```bash
llmraspa
```

One request:

```bash
llmraspa "GCMC of CO2 at 298 K and 1 bar on a high porosity MOF, 2000 cycles"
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

Each run writes `runs/<timestamp>_<mof>_<id>/` containing one folder per pressure (input, CIF, RASPA output, log), `job.json` with the request, intent, configuration and results, and `isotherm.png`.

## Layout

```
src/llmraspa/
  intent.py       LLM prompt, Pydantic schemas, pressure-grid computation
  llm.py          Gemini client wrapper (JSON output)
  discovery.py    MOFdb search
  cif.py          cell geometry -> supercell size; partial-charge detection
  raspa_input.py  defaults, validation against the RASPA install, input rendering
  runner.py       parallel RASPA execution
  parser.py       RASPA output parsing, isotherm assembly
  plotting.py     isotherm plot
  workflow.py     the pipeline (CLI and API front ends share it)
  cli.py, backend.py
  web/            FastAPI app + static page (vanilla JS, no build step)
examples/
```

## Defaults and caveats

- Force field `ExampleMOFsForceField` (DREIDING/UFF framework, TraPPE CO2) and molecule set `ExampleDefinitions`, both shipped with RASPA2. Override with the request or `SimulationIntent`.
- MOFdb hypothetical MOFs (hMOF) carry no partial charges, so framework electrostatics are off for them; CO2 uptakes are then underestimated relative to charged models.
- Default run length is 25,000 cycles after 5,000 initialization cycles. Shorter runs are fine for testing but give noisy averages.
