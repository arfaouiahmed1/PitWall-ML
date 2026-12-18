#!/usr/bin/env python3
"""Regenerate every published result from the tracked bronze data.

Steps: silver lake -> train (last 3 races held out, fixed seed) -> evaluate ->
leave-one-GP-out benchmark -> render README.md and docs/RESULTS.md.
CPU only; a few minutes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path("artifacts/eval")


def run(*args: str) -> None:
    print("+", " ".join(args), flush=True)
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    subprocess.run([sys.executable, *args], cwd=ROOT, env=env, check=True)


def main() -> None:
    run("scripts/silver_from_bronze.py")
    run(
        "-m", "pipelines.train",
        "--config", "configs/evaluation.yaml",
        "--output-dir", str(MODEL_DIR),
        "--require-real-data",
        "--no-bakeoff",
    )  # fmt: skip
    (ROOT / "results").mkdir(exist_ok=True)
    for name in ("metrics.json", "splits.json"):
        shutil.copyfile(ROOT / MODEL_DIR / name, ROOT / "results" / name)
    run("-m", "pipelines.evaluate")
    run("-m", "pipelines.degradation")
    run("-m", "pipelines.benchmark_gp_generality")
    run("scripts/render_results.py")


if __name__ == "__main__":
    main()
