#!/usr/bin/env python3
"""Build the race-level silver lake from the tracked bronze race laps.

Offline alternative to the release-backed seed in bootstrap_silver.py: each
bronze race file already carries session_id and lap_time_s, so silver is the same
rows under the file name the silver validator expects.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import polars as pl

from pitwall.data.silver_validation import require_complete_silver_lake

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bronze", type=Path, default=ROOT / "data" / "bronze")
    parser.add_argument("--silver", type=Path, default=ROOT / "data" / "silver" / "laps")
    parser.add_argument("--schedule", type=Path, default=ROOT / "configs" / "season_schedule.json")
    args = parser.parse_args()

    args.silver.mkdir(parents=True, exist_ok=True)
    for src in sorted(args.bronze.glob("season=*/event=*/session=R/laps.parquet")):
        session_id = pl.read_parquet(src, columns=["session_id"])["session_id"][0]
        shutil.copyfile(src, args.silver / f"{session_id}.parquet")

    report = require_complete_silver_lake(args.silver, args.schedule)
    print(f"silver ready: {report.summary()}")


if __name__ == "__main__":
    main()
