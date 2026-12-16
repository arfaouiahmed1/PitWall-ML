import pitwall_api.main as api
import pytest
from fastapi.testclient import TestClient

from pitwall.state.race_state import DriverState, RaceState

client = TestClient(api.app)


class FlatPace:
    """Every lap takes 90 s give or take, so the tests need no trained artifact."""

    def predict_quantiles(self, frame):
        return {0.1: [89.5] * len(frame), 0.5: [90.0] * len(frame), 0.9: [90.5] * len(frame)}


@pytest.fixture(autouse=True)
def race(monkeypatch):
    drivers = {
        number: DriverState(
            driver_number=number,
            position=position,
            gap_to_leader_s=float(position - 1),
            last_lap_s=90.0,
            last_lap_no=20,
            compound="MEDIUM",
            tyre_age=10,
            stint_no=1,
        )
        for position, number in enumerate((1, 4), start=1)
    }
    state = RaceState(session_id="test", drivers=drivers, total_laps=50)
    monkeypatch.setattr(api, "race_state", state)
    monkeypatch.setattr(api, "hybrid_model", FlatPace())
    monkeypatch.setattr(api, "pit_model", None)


def test_whatif_basic():
    r = client.post(
        "/whatif",
        json={
            "driver_number": 4,
            "target_pit_lap": 24,
            "target_compound": "HARD",
            "push_pace_delta_s": -0.2,
            "remaining_laps": 30,
            "current_lap": 20,
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["driver_number"] == 4
    assert "time_delta_s" in data
    assert "re_entry_position_dist" in data


def test_whatif_soft_compound():
    r = client.post(
        "/whatif",
        json={
            "driver_number": 1,
            "target_pit_lap": 18,
            "target_compound": "SOFT",
            "push_pace_delta_s": 0.0,
            "remaining_laps": 40,
            "current_lap": 15,
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert "time_delta_s" in data


def test_whatif_invalid_compound():
    r = client.post(
        "/whatif",
        json={
            "driver_number": 4,
            "target_pit_lap": 20,
            "target_compound": "BANANA",
            "push_pace_delta_s": 0.0,
            "remaining_laps": 30,
            "current_lap": 18,
        },
    )
    # should either normalise or 422 — either is fine, just not 500
    assert r.status_code in (200, 422)


def test_whatif_pit_in_past():
    # target_pit_lap before current_lap — should handle gracefully
    r = client.post(
        "/whatif",
        json={
            "driver_number": 4,
            "target_pit_lap": 10,
            "target_compound": "MEDIUM",
            "push_pace_delta_s": 0.0,
            "remaining_laps": 30,
            "current_lap": 20,
        },
    )
    assert r.status_code in (200, 422)


def test_whatif_unknown_driver():
    r = client.post("/whatif", json={"driver_number": 99, "target_pit_lap": 24})
    assert r.status_code == 404


def test_simulate_uses_the_current_race():
    r = client.post("/simulate", json={"laps_remaining": 5, "n_simulations": 50})
    assert r.status_code == 200
    assert sum(r.json()["win_prob"].values()) == pytest.approx(1.0)
