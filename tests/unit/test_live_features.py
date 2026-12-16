"""Live inputs must match what the champion models were trained on."""

from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from pitwall.features.live import live_features
from pitwall.features.pace import build_pace_features
from pitwall.ingestion.live_recorder import LiveRaceRecorder
from pitwall.ingestion.replay import ParquetReplaySource, ReplayConfig
from pitwall.models.pace.hybrid_model import HybridPaceModel
from pitwall.models.pace.lightgbm_model import PaceLightGBM, QuantileLightGBM
from pitwall.models.pit.lightgbm_pit import PitHazardLightGBM
from pitwall.models.tyre.lightgbm_tyre import TyreLightGBM
from pitwall.schemas.events import RaceEvent
from pitwall.state.race_state import RaceState

CHAMPION = Path(__file__).parents[2] / "artifacts" / "champion"
LAPS = [92.4, 91.8, 91.9, 91.5, 91.7, 91.4, 91.6, 91.2]
SECTORS = [30.4, 30.1, 30.3, 29.9, 30.0, 29.8, 30.2, 29.7]
TRAPS = [301.0, 303.0, 302.0, 305.0, 304.0, 306.0, 303.0, 308.0]
TOTAL_LAPS = 40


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
                    "duration_sector_1": SECTORS[number - 1],
                    "st_speed": TRAPS[number - 1],
                    "total_laps": TOTAL_LAPS,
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
            "duration_sector_1": SECTORS,
            "SpeedST": TRAPS,
        }
    )
    expected = build_pace_features(silver).tail(1)
    live = live_features(_state().drivers.values(), _state().session_id, TOTAL_LAPS)

    model = HybridPaceModel.load(CHAMPION / "model_hybrid")
    for column in set(model.feature_cols) - {"race_progress"}:
        assert live[column][0] == expected[column][0], column
    assert live["race_progress"][0] == len(LAPS) / TOTAL_LAPS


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


def test_replayed_laps_carry_what_the_models_need() -> None:
    bronze = CHAMPION.parents[1] / "data/bronze/season=2025/event=Abu_Dhabi_Grand_Prix/session=R"
    events = ParquetReplaySource(ReplayConfig(bronze_path=bronze))._load_events()

    payload = next(e.payload for e in events if e.payload["lap_number"] == 10)
    assert {"duration_sector_1", "st_speed", "fl_speed", "total_laps"} <= set(payload)


def test_recorder_predicts_with_the_hybrid_and_clients_get_no_history() -> None:
    from apps.api.pitwall_api.main import _driver_json

    state = _state()
    hybrid = HybridPaceModel.load(CHAMPION / "model_hybrid")
    recorder = LiveRaceRecorder(state=state, hybrid_model=hybrid)
    event = RaceEvent(source="test", event_type="lap", driver_number=1, event_ts=datetime.now(UTC))

    prediction = recorder.generate_inference(event)

    frame = live_features([state.drivers[1]], state.session_id, state.total_laps)
    assert prediction["q50"] == round(float(hybrid.predict_quantiles(frame)[0.5][0]), 3)
    assert "lap_context" not in _driver_json(state.drivers[1])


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
