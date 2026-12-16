"""Score a trained run on its held-out races and write one provenance-tagged report.

Every README figure comes from the JSON this script writes. The test set is every
valid-target lap of the final test races: no filtering on the label's size.
The old hybrid headline filtered on |next - current| < 2.5 s, which is also reported
(`hybrid_filtered_*`) so the difference stays visible.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
import polars as pl

from pipelines.train import load_config
from pitwall.evaluation.splits import apply_split, chronological_race_split
from pitwall.features.pace import build_pace_features
from pitwall.models.pace.hybrid_model import HybridPaceModel
from pitwall.models.pace.lightgbm_model import PaceLightGBM

FILTER_S = 2.5  # the old hybrid headline kept only laps with |next - current| below this
BOOTSTRAP_DRAWS = 2000


def _mae(y: np.ndarray, p: np.ndarray) -> float:
    return float(np.mean(np.abs(y - p)))


def _bootstrap_ci(err_a: np.ndarray, err_b: np.ndarray, seed: int) -> list[float]:
    """95% interval of mean(|err_a|) - mean(|err_b|), resampling laps."""
    rng = np.random.default_rng(seed)
    n = len(err_a)
    idx = rng.integers(0, n, size=(BOOTSTRAP_DRAWS, n))
    diffs = np.abs(err_a)[idx].mean(axis=1) - np.abs(err_b)[idx].mean(axis=1)
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return [float(lo), float(hi)]


def _git_sha() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    return out.stdout.strip() or "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/evaluation.yaml")
    parser.add_argument("--model-dir", type=Path, default=Path("artifacts/eval"))
    parser.add_argument("--output", type=Path, default=Path("results/report.json"))
    args = parser.parse_args()
    output = args.output

    cfg = load_config(args.config)
    training = cfg["training"]
    seed = int(training["random_state"])
    silver_root = Path(cfg["data"]["silver_path"]) / "laps"
    gold = build_pace_features(pl.read_parquet(sorted(silver_root.glob("*.parquet"))))

    splits = chronological_race_split(
        gold,
        n_test_races=training["test_races"],
        n_val_races=training["validation_races"],
        schedule_path=cfg["data"]["schedule_path"],
    )
    test = apply_split(gold, splits["test"]).filter(pl.col("is_scorable_lap"))

    y = test["next_lap_s"].to_numpy()
    persistence = test["lap_time_s"].to_numpy()
    point = PaceLightGBM.load(args.model_dir / "model").predict(test)
    hybrid_model = HybridPaceModel.load(args.model_dir / "model_hybrid")
    hybrid = hybrid_model.predict(test)
    q = hybrid_model.predict_quantiles(test)

    near = np.abs(y - persistence) < FILTER_S
    clean = test["is_valid_training_lap_target"].to_numpy()
    per_race = {
        sid: {
            "n": int(mask.sum()),
            "persistence_mae_s": _mae(y[mask], persistence[mask]),
            "hybrid_mae_s": _mae(y[mask], hybrid[mask]),
        }
        for sid in splits["test"]
        for mask in [(test["session_id"] == sid).to_numpy()]
    }
    report = {
        "git_sha": _git_sha(),
        "config": args.config,
        "seed": seed,
        "split": {k: v for k, v in splits.items() if k != "train"}
        | {"n_train_races": len(splits["train"])},
        "target": "next_lap_s",
        "n_test_laps": len(y),
        "metrics": {
            "persistence_mae_s": _mae(y, persistence),
            "point_lgbm_mae_s": _mae(y, point),
            "hybrid_mae_s": _mae(y, hybrid),
            "hybrid_rmse_s": float(np.sqrt(np.mean((y - hybrid) ** 2))),
            "hybrid_coverage_80_raw": float(np.mean((y >= q[0.1]) & (y <= q[0.9]))),
            "hybrid_minus_persistence_mae_95ci_s": _bootstrap_ci(y - hybrid, y - persistence, seed),
            "persistence_median_abs_s": float(np.median(np.abs(y - persistence))),
            "hybrid_median_abs_s": float(np.median(np.abs(y - hybrid))),
            "clean_next_lap_n": int(clean.sum()),
            "clean_next_lap_hybrid_mae_s": _mae(y[clean], hybrid[clean]),
            "clean_next_lap_persistence_mae_s": _mae(y[clean], persistence[clean]),
            "hybrid_filtered_n": int(near.sum()),
            "hybrid_filtered_mae_s": _mae(y[near], hybrid[near]),
            "persistence_filtered_mae_s": _mae(y[near], persistence[near]),
        },
        "per_test_race": per_race,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
