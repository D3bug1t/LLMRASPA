"""Runtime settings, read once from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    google_api_key: str | None
    llm_model: str
    raspa_dir: Path | None
    work_dir: Path
    max_workers: int | None

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        raspa_dir = os.getenv("RASPA_DIR")
        workers = os.getenv("LLMRASPA_MAX_WORKERS")
        return cls(
            google_api_key=os.getenv("GOOGLE_API_KEY") or None,
            llm_model=os.getenv("LLMRASPA_MODEL", "gemini-2.5-flash"),
            raspa_dir=Path(raspa_dir).expanduser() if raspa_dir else None,
            work_dir=Path(os.getenv("LLMRASPA_WORKDIR", ".")).expanduser().resolve(),
            max_workers=int(workers) if workers else None,
        )

    @property
    def runs_dir(self) -> Path:
        return self.work_dir / "runs"

    @property
    def plots_dir(self) -> Path:
        return self.work_dir / "Plots"

    @property
    def raspa_share(self) -> Path:
        if self.raspa_dir is None:
            raise RuntimeError("RASPA_DIR is not set. Point it at your RASPA install (the folder containing bin/simulate).")
        return self.raspa_dir / "share" / "raspa"

    def simulate_executable(self) -> str:
        if self.raspa_dir is not None:
            candidate = self.raspa_dir / "bin" / "simulate"
            if candidate.exists():
                return str(candidate)
        found = shutil.which("simulate")
        if found is None:
            raise RuntimeError("RASPA 'simulate' executable not found. Set RASPA_DIR or put simulate on PATH.")
        return found
