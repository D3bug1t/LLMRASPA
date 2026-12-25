"""Isotherm plotting."""

from __future__ import annotations

from pathlib import Path


def plot_isotherm(points: list[dict], framework: str, molecule: str, temperature_k: float, out_path: Path) -> Path:
    # Imported here: matplotlib adds ~0.5 s to start-up and is only needed once a run finishes.
    import matplotlib

    matplotlib.use("Agg")  # headless: works on servers and in WSL without a display
    import matplotlib.pyplot as plt

    out_path.parent.mkdir(parents=True, exist_ok=True)
    pressures = [p["pressure_bar"] for p in points]
    uptakes = [p["uptake_mol_kg"] for p in points]
    errors = [p.get("uptake_err") or 0 for p in points]

    fig, ax = plt.subplots(figsize=(7, 5))
    ax.errorbar(pressures, uptakes, yerr=errors, marker="o", mfc="white", capsize=3)
    ax.set_xlabel("Pressure (bar)")
    ax.set_ylabel("Absolute loading (mol/kg)")
    ax.set_title(f"{molecule} adsorption in {framework} at {temperature_k:g} K (GCMC)")
    ax.grid(True, linestyle="--", alpha=0.6)
    ax.set_xlim(left=0)
    ax.set_ylim(bottom=0)
    fig.tight_layout()
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path
