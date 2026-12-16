"""Fill missing numbers with what training saw, not with whatever is in the request."""

from __future__ import annotations

import polars as pl


def training_medians(df: pl.DataFrame, columns: list[str]) -> dict[str, float]:
    medians = {c: df[c].median() for c in columns if c in df.columns and df[c].dtype.is_numeric()}
    return {c: float(v) for c, v in medians.items() if v is not None}
