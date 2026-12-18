"""Monte Carlo race simulator.

The pace model forecasts each car once, from its current laps. From there a lap time
is drawn around that forecast and moved by the measured tyre wear and compound pace
(pipelines/degradation.py). A car that has not stopped yet does so once, when its
tyre reaches a typical stint length; one that has stopped stays out.
Fuel burn is the same for everyone and left out. Overtaking is not modelled.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import polars as pl

from pitwall.features.live import live_features
from pitwall.state.race_state import DriverState

PIT_LOSS_S = 22.0  # avg stationary + entry/exit
# Rivals stop within this many laps of the typical stint length.
STINT_SPREAD = 3
# Nobody stops for tyres with fewer laps than this left.
LAST_STOP_MARGIN = 5


@dataclass
class DriverStateSim:
    driver_id: str
    position: int
    current_time_s: float = 0.0
    gap_to_leader_s: float = 0.0
    compound: str = "MEDIUM"
    tyre_age: int = 0
    stint_no: int = 1
    lap_number: int = 1  # next lap to simulate


def inputs_from_state(
    states: list[DriverState], session_id: str, total_laps: int | None
) -> tuple[list[DriverStateSim], pl.DataFrame]:
    """Simulator drivers and their model features, for drivers with a timed lap."""
    leader_lap = max((s.last_lap_no or 0 for s in states), default=0)
    states = sorted(
        (
            s
            for s in states
            if (s.last_lap_s is not None or s.lap_times)
            and (s.last_lap_no or 0) >= leader_lap - 1  # retired cars are out
        ),
        key=lambda s: s.position or 999,
    )
    if not states:
        return [], pl.DataFrame()
    drivers = [
        DriverStateSim(
            driver_id=str(s.driver_number),
            position=s.position or 0,
            current_time_s=s.gap_to_leader_s or 0.0,
            gap_to_leader_s=s.gap_to_leader_s or 0.0,
            compound=s.compound,
            tyre_age=s.tyre_age or 0,
            stint_no=s.stint_no or 1,
            lap_number=s.last_lap_no or 1,
        )
        for s in states
    ]
    features = live_features(states, session_id, total_laps)
    if "rolling_median_5" in features.columns:
        # Anchor on recent pace so one in-lap or safety-car lap does not set the race.
        features = features.with_columns(
            pl.coalesce("rolling_median_5", "lap_time_s").alias("lap_time_s")
        )
    return drivers, features


def _run(
    drivers: list[DriverStateSim],
    n_simulations: int,
    laps_remaining: int,
    pace_model,
    wear: dict,
    features: pl.DataFrame | None,
    seed: int,
    pit_loss_s: float,
    deadline: float | None,
    target: int | None = None,
    scripted: bool = False,
    pit_offset: int | None = None,
    target_compound: str | None = None,
    push_pace_delta_s: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Finishing positions (sims, drivers), ``target``'s mean gap per lap and mean race time.

    With ``scripted`` the target stops only at ``pit_offset``, or never if that is None.
    """
    if pace_model is not None and features is None:
        raise ValueError("a pace model needs the drivers' feature rows")
    rng = np.random.default_rng(seed)
    shape = (n_simulations, len(drivers))

    if pace_model is not None:
        quantiles = pace_model.predict_quantiles(features)
        q10, q50, q90 = (np.asarray(quantiles[a], dtype=float) for a in (0.1, 0.5, 0.9))
    else:
        q50 = np.array([90.0 + 0.07 * d.tyre_age for d in drivers])
        q10, q90 = q50 - 0.6, q50 + 0.6
    sigma = np.maximum(q90 - q10, 0.2) / 2.563103

    def tyre(key: str, compound: np.ndarray, default: float) -> np.ndarray:
        values = np.full(compound.shape, default)
        for name, measured in wear.items():
            values[compound == name] = measured[key]
        return values

    def tyre_time(compound: np.ndarray, age: np.ndarray) -> np.ndarray:
        return tyre("pace_vs_medium_s", compound, 0.0) + tyre("wear_s_per_lap", compound, 0.0) * age

    def stint_end(compound: np.ndarray) -> np.ndarray:
        spread = rng.integers(-STINT_SPREAD, STINT_SPREAD + 1, size=shape)
        return tyre("typical_stint_laps", compound, np.inf) + spread

    start_age = np.tile([float(d.tyre_age) for d in drivers], (n_simulations, 1))
    start_compound = np.tile(np.array([d.compound for d in drivers]), (n_simulations, 1))
    # The forecast already includes the tyre each car is on now.
    baked_in = tyre_time(start_compound, start_age)
    age, compound = start_age.copy(), start_compound.astype("U12")
    stop_at = stint_end(compound)
    stopped = np.tile([d.stint_no > 1 for d in drivers], (n_simulations, 1))
    total = np.tile([float(d.current_time_s) for d in drivers], (n_simulations, 1))
    mean_gap = np.zeros(laps_remaining)

    for step in range(laps_remaining):
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("simulation deadline passed")
        pits = ~stopped & (age >= stop_at) & (laps_remaining - step > LAST_STOP_MARGIN)
        if target is not None and scripted:
            pits[:, target] = step == pit_offset

        lap_time = q50 + sigma * rng.standard_normal(shape)
        lap_time += tyre_time(compound, age) - baked_in
        if target is not None and push_pace_delta_s:
            lap_time[:, target] += push_pace_delta_s

        total += lap_time + pits * pit_loss_s
        fresh = np.where(compound == "HARD", "MEDIUM", "HARD")
        if target is not None and scripted and target_compound:
            fresh[:, target] = target_compound
        compound = np.where(pits, fresh, compound)
        age = np.where(pits, 0.0, age + 1)
        stopped |= pits
        if target is not None:
            mean_gap[step] = float(np.mean(total[:, target] - total.min(axis=1)))

    positions = np.argsort(np.argsort(total, axis=1, kind="stable"), axis=1) + 1
    race_time = 0.0 if target is None else float(total[:, target].mean())
    return positions, mean_gap, race_time


def simulate_race(
    drivers: list[DriverStateSim],
    n_simulations: int = 5000,
    laps_remaining: int = 20,
    pace_model=None,
    wear: dict | None = None,
    seed: int = 42,
    pit_loss_s: float = PIT_LOSS_S,
    features: pl.DataFrame | None = None,
    deadline: float | None = None,
) -> dict:
    """Win, podium and expected finishing position per driver.

    ``features`` holds one row per driver, in order; it is required with a pace model.
    Without models the pace and pit odds are fixed heuristics, for tests only.
    """
    if not drivers:
        return {"win_prob": {}, "podium_prob": {}, "expected_position": {}}
    positions, _, _ = _run(
        drivers,
        n_simulations,
        laps_remaining,
        pace_model,
        wear or {},
        features,
        seed,
        pit_loss_s,
        deadline,
    )
    ids = [d.driver_id for d in drivers]

    def per_driver(values: np.ndarray) -> dict[str, float]:
        return dict(zip(ids, values.tolist(), strict=True))

    return {
        "win_prob": per_driver((positions == 1).mean(axis=0)),
        "podium_prob": per_driver((positions <= 3).mean(axis=0)),
        "expected_position": per_driver(positions.mean(axis=0)),
        "n_simulations": n_simulations,
        "laps_remaining": laps_remaining,
    }


def simulate_what_if(
    drivers: list[DriverStateSim],
    driver_number: int | str,
    target_pit_lap: int,
    target_compound: str = "HARD",
    push_pace_delta_s: float = 0.0,
    remaining_laps: int = 30,
    current_lap: int = 20,
    n_simulations: int = 1000,
    pace_model=None,
    wear: dict | None = None,
    seed: int = 42,
    pit_loss_s: float = PIT_LOSS_S,
    features: pl.DataFrame | None = None,
    deadline: float | None = None,
) -> dict:
    """Compare one driver's scripted stop with stopping like everyone else.

    ``time_delta_s`` is the change in the driver's mean race time (negative is
    faster). Both runs share a seed, so the difference is not noise.
    A ``target_pit_lap`` outside the remaining laps means no further stop.
    """
    target = [d.driver_id for d in drivers].index(str(driver_number))
    offset = target_pit_lap - current_lap
    pit_offset = offset if 0 <= offset < remaining_laps else None
    compound = target_compound.upper()
    shared = (n_simulations, remaining_laps, pace_model, wear or {}, features, seed, pit_loss_s)

    base_pos, base_gap, base_time = _run(drivers, *shared, deadline, target=target)
    new_pos, new_gap, new_time = _run(
        drivers,
        *shared,
        deadline,
        target=target,
        scripted=True,
        pit_offset=pit_offset,
        target_compound=compound,
        push_pace_delta_s=push_pace_delta_s,
    )
    base, new = base_pos[:, target], new_pos[:, target]
    places, counts = np.unique(new, return_counts=True)
    distribution = {int(p): float(c) / n_simulations for p, c in zip(places, counts, strict=True)}

    return {
        "re_entry_position_dist": distribution,
        "baseline_position_dist": {int(p): float((base == p).mean()) for p in np.unique(base)},
        "time_delta_s": new_time - base_time,
        "win_prob_delta": float((new == 1).mean() - (base == 1).mean()),
        "baseline_win_prob": float((base == 1).mean()),
        "whatif_win_prob": float((new == 1).mean()),
        "baseline_expected_position": float(base.mean()),
        "whatif_expected_position": float(new.mean()),
        "baseline_p_podium": float((base <= 3).mean()),
        "whatif_p_podium": float((new <= 3).mean()),
        "gap_trajectory": [
            {"lap": current_lap + i, "baseline": float(b), "whatif": float(w)}
            for i, (b, w) in enumerate(zip(base_gap, new_gap, strict=True))
        ],
        "n_simulations": n_simulations,
    }
