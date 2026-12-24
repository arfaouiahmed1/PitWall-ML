"""The race pages read recorded laps directly, without a running replay."""

import pytest
from fastapi.testclient import TestClient
from pitwall_api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as running:
        yield running


@pytest.fixture(scope="module")
def race(client):
    ids = [s["id"] for s in client.get("/race/sessions").json()]
    return next(i for i in ids if "2025" in i and "abu-dhabi" in i)


def test_tower_shows_the_field_with_forecasts(client, race):
    tower = client.get("/race/tower", params={"replay_id": race, "lap": 20}).json()
    assert tower["lap"] == 20
    assert tower["rows"][0]["gap_to_leader_s"] == 0
    forecast = tower["rows"][0]["forecast"]
    assert forecast["q10"] <= forecast["q50"] <= forecast["q90"]


def test_trace_marks_a_held_out_race(client, race):
    trace = client.get("/race/trace", params={"replay_id": race, "driver": 4}).json()
    assert trace["held_out"] is True
    assert trace["mean_miss_s"] > 0
    assert trace["laps"][10]["q50"] > 0
