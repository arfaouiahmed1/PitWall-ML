"""Model inputs for a race in progress, built by the same code as the training table."""

from __future__ import annotations

from collections.abc import Iterable

import polars as pl

from pitwall.features.pace import build_pace_features
from pitwall.state.race_state import LAP_CONTEXT, DriverState

_SCHEMA = {
    "session_id": pl.Utf8,
    "driver_number": pl.Utf8,
    "driver_id": pl.Utf8,
    "team_id": pl.Utf8,
    "lap_number": pl.Float64,
    "lap_time_s": pl.Float64,
    "compound": pl.Utf8,
    "tyre_age": pl.Float64,
    "stint_no": pl.Float64,
    "position": pl.Float64,
    "gap_ahead_s": pl.Float64,
    "gap_behind_s": pl.Float64,
    **dict.fromkeys(LAP_CONTEXT.values(), pl.Float64),
}


def _lap_rows(ds: DriverState, session_id: str) -> list[dict]:
    """One row per remembered lap, assuming the history ends at the last lap seen."""
    times = ds.lap_times or [ds.last_lap_s]
    context = ds.lap_context if len(ds.lap_context) == len(times) else [{}] * len(times)
    last_lap = ds.last_lap_no or len(times)
    rows = []
    backs = range(len(times) - 1, -1, -1)
    for back, lap_time, extra in zip(backs, times, context, strict=True):
        rows.append(
            {
                **extra,
                "session_id": session_id,
                "driver_number": str(ds.driver_number),
                # Lap events carry no driver code, so the models treat the driver as unseen.
                "driver_id": "UNKNOWN",
                "team_id": ds.team_name or "UNKNOWN",
                "lap_number": float(last_lap - back),
                "lap_time_s": lap_time,
                "compound": ds.compound,
                "tyre_age": float(max((ds.tyre_age or 0) - back, 0)),
                "stint_no": float(ds.stint_no or 1),
                "position": float(ds.position or 0),
                "gap_ahead_s": ds.gap_ahead_s if back == 0 else None,
                "gap_behind_s": ds.gap_behind_s if back == 0 else None,
            }
        )
    return rows


def lap_row(ds: DriverState, session_id: str) -> dict:
    """The model input row for the driver's latest lap."""
    return _lap_rows(ds, session_id)[-1]


def lap_features(rows: list[dict], total_laps: int | None) -> pl.DataFrame:
    """Features for every row, so a whole race can be scored lap by lap."""
    gold = build_pace_features(pl.DataFrame(rows, schema=_SCHEMA))
    return _with_race_columns(gold, total_laps)


def _with_race_columns(frame: pl.DataFrame, total_laps: int | None) -> pl.DataFrame:
    return frame.with_columns(
        (pl.col("lap_number") / total_laps if total_laps else pl.lit(0.5)).alias("race_progress"),
        (pl.col("tyre_age") ** 2).alias("tyre_age_sq"),
        (pl.col("tyre_age") + 1).alias("stint_lap"),
    )


def live_features(
    drivers: Iterable[DriverState], session_id: str, total_laps: int | None = None
) -> pl.DataFrame:
    """Return one feature row per driver, in the order given.

    Without ``total_laps`` (the published race distance) race progress is taken as halfway.
    """
    drivers = list(drivers)
    rows = [row for ds in drivers for row in _lap_rows(ds, session_id)]
    gold = build_pace_features(pl.DataFrame(rows, schema=_SCHEMA))
    latest = gold.group_by("driver_number", maintain_order=True).agg(pl.all().last())
    order = pl.DataFrame({"driver_number": [str(ds.driver_number) for ds in drivers]})
    joined = order.join(latest, on="driver_number", how="left", maintain_order="left")
    return _with_race_columns(joined, total_laps)
