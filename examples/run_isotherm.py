"""Run a CO2 isotherm on a named MOF without the LLM step.

    python examples/run_isotherm.py hMOF-6 --points 5 --max-bar 1 --cycles 1000 --init 500
"""

import argparse
import json
import logging

from llmraspa.config import Settings
from llmraspa.intent import DiscoveryFilters, Intent, PressureSpec, SimulationIntent
from llmraspa.workflow import WorkflowEngine

parser = argparse.ArgumentParser()
parser.add_argument("framework")
parser.add_argument("--molecule", default="CO2")
parser.add_argument("--temperature", type=float, default=298.0)
parser.add_argument("--points", type=int, default=5)
parser.add_argument("--max-bar", type=float, default=1.0)
parser.add_argument("--cycles", type=int, default=1000)
parser.add_argument("--init", type=int, default=500)
args = parser.parse_args()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
engine = WorkflowEngine(Settings.from_env())

intent = Intent(
    simulation=SimulationIntent(
        framework_name=args.framework,
        molecule=args.molecule,
        temperature_k=args.temperature,
        pressure=PressureSpec(n_points=args.points, max_pa=args.max_bar * 1e5),
        cycles=args.cycles,
        init_cycles=args.init,
    ),
    discovery=DiscoveryFilters(),
)
candidate = engine.candidates(intent)[0]
result = engine.simulate(intent, candidate)
print(json.dumps(result["isotherm"], indent=2))
print("Plot:", result["isotherm_file"])
