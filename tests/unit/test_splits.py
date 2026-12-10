import polars as pl
import pytest

from pitwall.evaluation.splits import chronological_race_split


def test_chronological_split_no_leakage():
    rows = [
        {"session_id": f"2024_R{i}", "driver_number": 1, "lap_time_s": 90.0}
        for i in range(6)
        for _ in range(5)
    ]
    df = pl.DataFrame(rows)
    splits = chronological_race_split(df, n_test_races=2, n_val_races=1)
    # train/test disjoint
    assert set(splits["train"]).isdisjoint(splits["test"])
    assert set(splits["train"]).isdisjoint(splits["validation"])
    assert set(splits["validation"]).isdisjoint(splits["test"])
    # chronological order preserved (train sessions earlier lexicographically)
    all_sessions = splits["train"] + splits["validation"] + splits["test"]
    assert all_sessions == sorted(all_sessions)


def test_split_follows_calendar_not_alphabet(tmp_path):
    # Alphabetical order would put Abu Dhabi (last round) first and Bahrain (round 1) last.
    schedule = tmp_path / "schedule.json"
    schedule.write_text(
        '[{"season": 2025, "rounds": ['
        '{"round": 1, "event_name": "Bahrain Grand Prix"},'
        '{"round": 2, "event_name": "Monaco Grand Prix"},'
        '{"round": 3, "event_name": "Italian Grand Prix"},'
        '{"round": 4, "event_name": "Abu Dhabi Grand Prix"}]}]'
    )
    df = pl.DataFrame(
        {
            "session_id": [
                f"2025_{e}_R"
                for e in (
                    "Abu Dhabi Grand Prix",
                    "Bahrain Grand Prix",
                    "Italian Grand Prix",
                    "Monaco Grand Prix",
                )
            ]
        }
    )
    splits = chronological_race_split(df, n_test_races=1, n_val_races=1, schedule_path=schedule)
    assert splits["train"] == ["2025_Bahrain Grand Prix_R", "2025_Monaco Grand Prix_R"]
    assert splits["validation"] == ["2025_Italian Grand Prix_R"]
    assert splits["test"] == ["2025_Abu Dhabi Grand Prix_R"]


def test_unknown_session_fails_loudly(tmp_path):
    schedule = tmp_path / "schedule.json"
    schedule.write_text('[{"season": 2025, "rounds": []}]')
    df = pl.DataFrame({"session_id": ["2025_Nowhere Grand Prix_R"] * 4})
    with pytest.raises(ValueError, match="missing from race schedule"):
        chronological_race_split(df, schedule_path=schedule)


def test_real_calendar_puts_late_2025_races_in_test():
    names = ["Abu Dhabi", "Qatar", "São Paulo", "Singapore", "Bahrain", "Monaco", "Italian"]
    df = pl.DataFrame({"session_id": [f"2025_{n} Grand Prix_R" for n in names]})
    splits = chronological_race_split(df, n_test_races=2, n_val_races=1)
    assert splits["test"] == ["2025_Qatar Grand Prix_R", "2025_Abu Dhabi Grand Prix_R"]
    assert "2025_Qatar Grand Prix_R" not in splits["train"]
