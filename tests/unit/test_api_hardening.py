"""Requests must not escape folders, stall the server or grow metrics without limit."""

import pytest
from fastapi.testclient import TestClient
from pitwall_api.main import app

from pitwall.storage.parquet_writer import ParquetPartitionWriter


@pytest.mark.parametrize("session_id", ["../x", "/tmp/x", "a/b", "..", " ", "x" * 65])
def test_writer_rejects_ids_that_leave_the_folder(tmp_path, session_id):
    with pytest.raises(ValueError):
        ParquetPartitionWriter(session_id=session_id, base_dir=tmp_path / "live")
    assert not (tmp_path / "live").exists()


@pytest.mark.parametrize("body", [{"laps_remaining": 100000}, {"n_simulations": 5000}])
def test_simulate_rejects_oversized_runs(body):
    assert TestClient(app).post("/simulate", json=body).status_code == 422


def test_unknown_paths_share_one_metric_label():
    client = TestClient(app)
    client.get("/probe-12345")
    metrics = client.get("/metrics").text
    assert "probe-12345" not in metrics
    assert 'endpoint="unmatched"' in metrics
