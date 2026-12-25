"""Turn a natural-language request into a validated simulation + MOF-search intent.

The LLM only *extracts* what the user asked for. Anything computed (the pressure grid,
unit conversions that follow from it) is done deterministically in code, so a model
arithmetic slip cannot silently change the simulation.
"""

from __future__ import annotations

import logging
import math
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from .llm import GeminiClient, LLMError

log = logging.getLogger(__name__)


class PressureSpec(BaseModel):
    """Either an explicit list of pressures, or a grid description. All values in Pa."""

    values_pa: list[float] | None = None
    n_points: int | None = Field(None, ge=1, le=100)
    min_pa: float | None = Field(None, ge=0)
    max_pa: float | None = Field(None, gt=0)
    spacing: Literal["linear", "log"] = "linear"

    @field_validator("spacing", mode="before")
    @classmethod
    def _default_spacing(cls, v):
        return "linear" if v is None else v

    def to_list(self) -> list[float] | None:
        if self.values_pa:
            return [float(p) for p in self.values_pa]
        if self.max_pa is None:
            return None
        n = self.n_points or 1
        if n == 1:
            return [self.max_pa]
        if self.spacing == "log":
            lo = self.min_pa if self.min_pa else self.max_pa / 100.0
            ratio = math.log(self.max_pa / lo) / (n - 1)
            grid = [lo * math.exp(i * ratio) for i in range(n)]
            grid[-1] = self.max_pa
            return grid
        if self.min_pa is None:
            # "N points up to X": X/N, 2X/N, ..., X
            return [(i + 1) * self.max_pa / n for i in range(n)]
        step = (self.max_pa - self.min_pa) / (n - 1)
        grid = [self.min_pa + i * step for i in range(n)]
        grid[-1] = self.max_pa
        if grid[0] == 0:  # GCMC at exactly 0 Pa is meaningless
            grid[0] = grid[1] / 10.0
        return grid


class SimulationIntent(BaseModel):
    framework_name: str | None = None
    temperature_k: float | None = Field(None, gt=0)
    pressure: PressureSpec | None = None
    unit_cells: list[int] | None = None
    helium_void_fraction: float | None = Field(None, ge=0, le=1)
    cycles: int | None = Field(None, gt=0)
    init_cycles: int | None = Field(None, ge=0)
    forcefield: str | None = None
    cutoff_angstrom: float | None = Field(None, gt=0)
    molecule: str | None = None
    charge_method: Literal["auto", "cif", "eqeq", "qeq", "none"] | None = None

    @field_validator("charge_method", mode="before")
    @classmethod
    def _charge_method(cls, v):
        return None if v in (None, "", "auto") else str(v).lower()

    @field_validator("unit_cells")
    @classmethod
    def _three_cells(cls, v):
        if v is not None and (len(v) != 3 or any(c < 1 for c in v)):
            raise ValueError("unit_cells must be three positive integers")
        return v


class DiscoveryFilters(BaseModel):
    """Arguments accepted by mofdb_client.fetch(). Lengths in Angstrom, areas in m2/g or m2/cm3."""

    name: str | None = None
    mofid: str | None = None
    mofkey: str | None = None
    database: str | None = None
    vf_min: float | None = None
    vf_max: float | None = None
    lcd_min: float | None = None
    lcd_max: float | None = None
    pld_min: float | None = None
    pld_max: float | None = None
    sa_m2g_min: float | None = None
    sa_m2g_max: float | None = None
    sa_m2cm3_min: float | None = None
    sa_m2cm3_max: float | None = None
    limit: int = Field(20, ge=1, le=200)

    @field_validator("limit", mode="before")
    @classmethod
    def _default_limit(cls, v):
        return 20 if v is None else v


class Intent(BaseModel):
    simulation: SimulationIntent
    discovery: DiscoveryFilters


PROMPT = """You extract parameters for a GCMC adsorption simulation (RASPA) and for a MOF database search
from a user's request. Return ONLY a JSON object with exactly this structure (use null when not stated):

{
  "simulation": {
    "framework_name": string|null,       // only if the user names a specific MOF
    "temperature_k": number|null,        // Kelvin (convert from C if needed)
    "pressure": {                        // null if no pressure is mentioned
      "values_pa": [number]|null,        // explicit pressures the user listed, converted to Pa, in order
      "n_points": integer|null,          // number of isotherm points, if requested
      "min_pa": number|null,             // lower end of a requested range, in Pa
      "max_pa": number|null,             // upper end / "up to X", in Pa
      "spacing": "linear"|"log"          // "log" only if the user asks for logarithmic spacing
    },
    "unit_cells": [int,int,int]|null,
    "helium_void_fraction": number|null,
    "cycles": integer|null,              // production cycles
    "init_cycles": integer|null,         // initialization cycles
    "forcefield": string|null,           // a RASPA force-field folder name, only if the user names one
    "cutoff_angstrom": number|null,
    "molecule": string|null,             // adsorbate, e.g. "CO2", "methane", "N2"
    "charge_method": "cif"|"eqeq"|"qeq"|"none"|null  // framework charges, only if the user specifies them
  },
  "discovery": {
    "name": null, "mofid": null, "mofkey": null, "database": null,
    "vf_min": number|null, "vf_max": number|null,         // void fraction, 0-1
    "lcd_min": number|null, "lcd_max": number|null,       // largest cavity diameter, Angstrom
    "pld_min": number|null, "pld_max": number|null,       // pore limiting diameter, Angstrom
    "sa_m2g_min": number|null, "sa_m2g_max": number|null, // gravimetric surface area, m2/g
    "sa_m2cm3_min": number|null, "sa_m2cm3_max": number|null,
    "limit": integer                                       // default 20
  }
}

Rules:
- Pressure units: 1 bar = 100000 Pa, 1 atm = 101325 Pa, 1 kPa = 1000 Pa, 1 MPa = 1000000 Pa.
- Do NOT compute pressure grids yourself. For "10 points up to 1 bar" return n_points=10, max_pa=100000.
  For "0.1, 0.5 and 1 bar" return values_pa=[10000, 50000, 100000]. For "at 1 bar" return values_pa=[100000].
- All pore sizes are in Angstrom (1 nm = 10 Angstrom).
- Adsorbate models such as "TraPPE for CO2" describe the molecule, not the framework force field:
  set "forcefield": "TraPPE" only so the tool can map it; never invent other force-field names.
- Map qualitative descriptions to filters only when the user uses them:
  "high surface area" -> sa_m2g_min 1500; "high porosity" -> vf_min 0.6;
  "microporous" (pores < 2 nm) -> lcd_max 20; "large pore" -> lcd_min 10.
- Never invent values the user did not ask for.
"""


def mock_intent() -> Intent:
    """Fixed intent used when no API key is configured (offline demo / development)."""
    return Intent(
        simulation=SimulationIntent(temperature_k=298.0, pressure=PressureSpec(values_pa=[100000]), molecule="CO2"),
        discovery=DiscoveryFilters(vf_min=0.6, sa_m2g_min=1500, lcd_max=20),
    )


class IntentExtractor:
    def __init__(self, llm: GeminiClient | None):
        self.llm = llm

    def extract(self, query: str) -> Intent:
        if self.llm is None:
            log.warning("No GOOGLE_API_KEY set: using the built-in mock intent instead of the LLM.")
            return mock_intent()
        data = self.llm.generate_json(f"{PROMPT}\nUSER REQUEST: {query}")
        try:
            return Intent.model_validate(data)
        except ValidationError as exc:
            raise LLMError(f"LLM output did not match the intent schema:\n{exc}") from exc
