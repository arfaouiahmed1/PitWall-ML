"""Measure tyre wear: seconds lost per lap of tyre age, by compound.

In one race every car shares the fuel load and track state of a given lap, so a
regression with a driver effect and a lap effect separates those from tyre age.
Fitted on training races only, then checked on the held-out ones by forecasting
a lap ``HORIZON`` laps ahead inside the same stint, with and without the wear term.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import polars as pl

from pipelines.train import load_config
from pitwall.evaluation.splits import chronological_race_split

COMPOUNDS = ("SOFT", "MEDIUM", "HARD")
REFERENCE = "MEDIUM"
# A compound needs this many clean laps in a race before its slope counts.
MIN_LAPS = 60
# Laps this much slower than the race median are traffic or trouble, not tyre.
OUTLIER_FACTOR = 1.07
HORIZON = 10


def clean_laps(laps: pl.DataFrame) -> pl.DataFrame:
    return laps.filter(
        (pl.col("track_status") == "1")
        & ~pl.col("is_pit_in")
        & ~pl.col("is_pit_out")
        & pl.col("lap_time_s").is_not_null()
        & pl.col("tyre_age").is_not_null()
        & pl.col("compound").is_in(COMPOUNDS)
        & (pl.col("lap_number") > 1)
    ).filter(
        pl.col("lap_time_s") < OUTLIER_FACTOR * pl.col("lap_time_s").median().over("session_id")
    )


def fit_race(race: pl.DataFrame) -> tuple[dict[str, tuple[float, float, int]], float]:
    """(slope, offset to the reference compound, laps) per compound, and the lap trend."""
    drivers = race["driver_number"].to_dummies().to_numpy()
    numbers = race["lap_number"].to_numpy()
    lap_values = np.unique(numbers)
    # The first lap and first driver are the baseline.
    lap_dummies = (numbers[:, None] == lap_values[None, 1:]).astype(float)
    compound = race["compound"].to_numpy()
    present = [c for c in COMPOUNDS if (compound == c).any()]
    offsets = [(compound == c).astype(float) for c in present if c != REFERENCE]
    age = race["tyre_age"].to_numpy().astype(float)
    slopes = [np.where(compound == c, age, 0.0) for c in present]
    design = np.column_stack([drivers, lap_dummies, *offsets, *slopes])
    beta, *_ = np.linalg.lstsq(design, race["lap_time_s"].to_numpy(), rcond=None)

    lap_effects = np.concatenate([[0.0], beta[drivers.shape[1] :][: lap_dummies.shape[1]]])
    trend = float(np.polyfit(lap_values, lap_effects, 1)[0])
    tail = beta[drivers.shape[1] + lap_dummies.shape[1] :]
    offset = dict(zip([c for c in present if c != REFERENCE], tail, strict=False))
    result = {}
    for c, slope in zip(present, tail[len(offsets) :], strict=True):
        count = int((compound == c).sum())
        if count >= MIN_LAPS:
            result[c] = (float(slope), float(offset.get(c, 0.0)), count)
    return result, trend


def stint_lengths(laps: pl.DataFrame) -> dict[str, int]:
    """Median tyre age at which cars came in, per compound."""
    ended = laps.filter(pl.col("is_pit_in") & pl.col("compound").is_in(COMPOUNDS))
    return {c: int(ended.filter(pl.col("compound") == c)["tyre_age"].median()) for c in COMPOUNDS}


def check(laps: pl.DataFrame, slopes: dict[str, float], trend: float) -> dict:
    """Error of forecasting a lap HORIZON laps later in the same stint."""
    keys = ["session_id", "driver_number", "stint_no"]
    later = laps.select(
        *keys, (pl.col("lap_number") - HORIZON).alias("lap_number"), later="lap_time_s"
    )
    pairs = laps.join(later, on=[*keys, "lap_number"])
    change = (pairs["later"] - pairs["lap_time_s"]).to_numpy()
    wear = np.array([slopes[c] for c in pairs["compound"]]) * HORIZON
    drift = trend * HORIZON
    return {
        "horizon_laps": HORIZON,
        "n_pairs": len(change),
        "mae_same_as_now_s": float(np.mean(np.abs(change))),
        "mae_lap_trend_only_s": float(np.mean(np.abs(change - drift))),
        "mae_with_wear_s": float(np.mean(np.abs(change - drift - wear))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/evaluation.yaml")
    parser.add_argument("--output", type=Path, default=Path("results/degradation.json"))
    args = parser.parse_args()

    cfg = load_config(args.config)
    silver = Path(cfg["data"]["silver_path"]) / "laps"
    laps = pl.concat(
        [pl.read_parquet(f) for f in sorted(silver.glob("*.parquet"))], how="diagonal_relaxed"
    )
    splits = chronological_race_split(
        laps,
        n_test_races=cfg["training"]["test_races"],
        n_val_races=cfg["training"]["validation_races"],
        schedule_path=cfg["data"]["schedule_path"],
    )
    train = laps.filter(pl.col("session_id").is_in(splits["train"]))
    test = laps.filter(pl.col("session_id").is_in(splits["test"]))

    per_race = [fit_race(race) for race in clean_laps(train).partition_by("session_id")]
    trend = float(np.median([t for _, t in per_race]))
    compounds = {}
    stints = stint_lengths(train)
    for c in COMPOUNDS:
        fits = [f[c] for f, _ in per_race if c in f]
        slopes = np.array([slope for slope, _, _ in fits])
        compounds[c] = {
            "wear_s_per_lap": float(np.median(slopes)),
            "wear_quartiles_s_per_lap": [float(q) for q in np.quantile(slopes, [0.25, 0.75])],
            "pace_vs_medium_s": float(np.median([offset for _, offset, _ in fits])),
            "typical_stint_laps": stints[c],
            "races": len(fits),
        }

    report = {
        "lap_trend_s_per_lap": trend,
        "compounds": compounds,
        "held_out_check": check(
            clean_laps(test), {c: v["wear_s_per_lap"] for c, v in compounds.items()}, trend
        ),
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
