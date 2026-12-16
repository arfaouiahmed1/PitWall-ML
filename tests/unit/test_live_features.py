"""Live inputs must match what the champion models were trained on."""

from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from pitwall.features.live import live_features
from pitwall.features.pace import build_pace_features
from pitwall.models.pace.hybrid_model import HybridPaceModel
from pitwall.models.pace.lightgbm_model import PaceLightGBM, QuantileLightGBM
from pitwall.models.pit.lightgbm_pit import PitHazardLightGBM
from pitwall.models.tyre.lightgbm_tyre import TyreLightGBM
from pitwall.schemas.events import RaceEvent
from pitwall.state.race_state import RaceState

CHAMPION = Path(__file__).parents[2] / "artifacts" / "champion"
LAPS = [92.4, 91.8, 91.9, 91.5, 91.7, 91.4, 91.6, 91.2]


def _state(last_lap_s: float = LAPS[-1]) -> RaceState:
    state = RaceState(session_id="2025_Test Grand Prix_R")
    for number, lap_time in enumerate([*LAPS[:-1], last_lap_s], start=1):
        state.apply(
            RaceEvent(
                source="test",
                event_type="lap",
                driver_number=1,
                event_ts=datetime.now(UTC),
                payload={
                    "lap_number": number,
                    "lap_time_s": lap_time,
                    "compound": "MEDIUM",
                    "tyre_age": number,
                    "position": 3,
                    "stint": 1,
                    "team": "McLaren",
                },
            )
        )
    return state


def test_live_history_features_match_training_features() -> None:
    silver = pl.DataFrame(
        {
            "session_id": ["2025_Test Grand Prix_R"] * len(LAPS),
            "driver_number": ["1"] * len(LAPS),
            "driver_id": ["UNKNOWN"] * len(LAPS),
            "team_id": ["McLaren"] * len(LAPS),
            "lap_number": [float(n) for n in range(1, len(LAPS) + 1)],
            "lap_time_s": LAPS,
            "compound": ["MEDIUM"] * len(LAPS),
            "tyre_age": [float(n) for n in range(1, len(LAPS) + 1)],
            "stint_no": [1.0] * len(LAPS),
            "position": [3.0] * len(LAPS),
        }
    )
    expected = build_pace_features(silver).tail(1)
    live = live_features(_state().drivers.values(), _state().session_id)

    model = HybridPaceModel.load(CHAMPION / "model_hybrid")
    for column in set(model.feature_cols) - {"race_progress"}:
        assert live[column][0] == expected[column][0], column


@pytest.mark.parametrize(
    ("folder", "cls", "method"),
    [
        ("model", PaceLightGBM, "predict"),
        ("model_quantile", QuantileLightGBM, "predict"),
        ("model_hybrid", HybridPaceModel, "predict_quantiles"),
        ("model_tyre", TyreLightGBM, "predict"),
        ("model_pit", PitHazardLightGBM, "predict_proba"),
    ],
)
def test_every_champion_model_accepts_live_features(folder, cls, method) -> None:
    state = _state()
    frame = live_features(state.drivers.values(), state.session_id)
    model = cls.load(CHAMPION / folder)

    assert set(model.feature_cols) <= set(frame.columns)
    getattr(model, method)(frame)


def test_api_serves_the_model_not_the_heuristic() -> None:
    from fastapi.testclient import TestClient

    from apps.api.pitwall_api import main

    with TestClient(main.app) as client:
        previous = main.race_state
        try:
            main.race_state = _state()
            prediction = client.get("/predictions/pace").json()[0]
        finally:
            main.race_state = previous

    assert prediction["model_version"] != "heuristic-fallback"
    heuristic = LAPS[-1] + len(LAPS) * 0.08
    assert prediction["q50"] != pytest.approx(heuristic, abs=1e-3)
