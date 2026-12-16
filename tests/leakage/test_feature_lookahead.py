"""A feature for lap N must not change when the laps after N are removed."""

from pathlib import Path

import polars as pl

from pitwall.features.pace import build_pace_features, get_feature_columns

SESSION = Path(__file__).parents[2] / (
    "data/bronze/season=2025/event=Abu_Dhabi_Grand_Prix/session=R/laps.parquet"
)


def test_pace_features_ignore_future_laps() -> None:
    silver = pl.read_parquet(SESSION).with_columns(pl.lit("race").alias("session_id"))
    full = build_pace_features(silver)
    # race_progress divides by the race distance, which is published before the start.
    columns = [c for c in get_feature_columns(full) if c != "race_progress"]

    for lap in (10, 25, 40):
        seen = build_pace_features(silver.filter(pl.col("lap_number") <= lap))
        rows = pl.col("lap_number") == lap
        expected = full.filter(rows).sort("driver_number").select(columns)
        actual = seen.filter(rows).sort("driver_number").select(columns)
        changed = [c for c in columns if not expected[c].equals(actual[c])]
        assert not changed, f"lap {lap}: {changed}"
