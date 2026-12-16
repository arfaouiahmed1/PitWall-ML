"""Monte Carlo race simulator: samples lap-time quantiles and pit stops.

Every simulation advances one lap at a time in a single model batch. The lap time
is drawn from a Gaussian with mu=q50 and sigma from the 80% interval. Rolling pace
and weather stay at their last observed values; tyre age, stint, compound, lap
number and position in the race move with the simulation. Overtaking is not modelled.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import polars as pl

from pitwall.features.live import live_features
from pitwall.state.race_state import DriverState

PIT_LOSS_S = 22.0  # avg stationary + entry/exit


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
    states = sorted(
        (s for s in states if s.last_lap_s is not None or s.lap_times),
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
    pit_model,
    features: pl.DataFrame | None,
    seed: int,
    pit_loss_s: float,
    deadline: float | None,
    target: int | None = None,
    pit_offset: int | None = None,
    target_compound: str | None = None,
    push_pace_delta_s: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Return finishing positions (sims, drivers) and, for ``target``, its gap per lap."""
    if pace_model is not None and features is None:
        raise ValueError("a pace model needs the drivers' feature rows")
    rng = np.random.default_rng(seed)
    shape = (n_simulations, len(drivers))
    age = np.tile([d.tyre_age for d in drivers], (n_simulations, 1))
    stint = np.tile([d.stint_no for d in drivers], (n_simulations, 1))
    compound = np.tile(np.array([d.compound for d in drivers], dtype=object), (n_simulations, 1))
    total = np.tile([float(d.current_time_s) for d in drivers], (n_simulations, 1))
    start_lap = np.tile([d.lap_number for d in drivers], (n_simulations, 1))
    base = None if features is None else pl.concat([features] * n_simulations)
    mean_gap = np.zeros(laps_remaining)

    for step in range(laps_remaining):
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("simulation deadline passed")
        frame = None
        if base is not None:
            lap = start_lap + step + 1
            columns = {
                "tyre_age": age,
                "tyre_age_sq": age**2,
                "stint_lap": age + 1,
                "stint_no": stint,
                "lap_number": lap,
                "race_progress": lap / (start_lap + laps_remaining),
            }
            frame = base.with_columns(
                *(pl.Series(name, values.ravel()) for name, values in columns.items()),
                pl.Series("compound", compound.ravel().tolist(), dtype=pl.Utf8),
            )

        if pace_model is not None:
            quantiles = pace_model.predict_quantiles(frame)
            q10, q50, q90 = (np.asarray(quantiles[a]).reshape(shape) for a in (0.1, 0.5, 0.9))
        else:
            q50 = 90.0 + 0.07 * age
            q10, q90 = q50 - 0.6, q50 + 0.6

        if pit_model is not None:
            horizon_prob = np.clip(pit_model.predict_proba(frame), 0.0, 0.95).reshape(shape)
            # The model answers "pits within `horizon` laps"; sampling needs one lap.
            pit_prob = 1.0 - (1.0 - horizon_prob) ** (1.0 / pit_model.horizon)
        else:
            pit_prob = np.select([age >= 14, age >= 12], [0.35, 0.12], 0.015)

        pits = rng.random(shape) < pit_prob
        if target is not None and pit_offset is not None:
            # A scripted stop is the driver's only stop.
            pits[:, target] = step == pit_offset

        sigma = np.maximum(q90 - q10, 0.2) / 2.563103
        lap_time = np.clip(rng.normal(q50, sigma), q10 - 1.0, q90 + 2.0)
        if target is not None and push_pace_delta_s:
            lap_time[:, target] += push_pace_delta_s
            if push_pace_delta_s < 0:
                worn = np.where(age[:, target] > 10, age[:, target] / 15.0, 0.0)
                lap_time[:, target] += -push_pace_delta_s * 0.2 * worn

        total += lap_time + pits * pit_loss_s
        fresh = np.where(compound == "MEDIUM", "HARD", "MEDIUM")
        if target is not None and pit_offset is not None and target_compound:
            fresh[:, target] = target_compound
        compound = np.where(pits, fresh, compound)
        age = np.where(pits, 0, age + 1)
        stint = stint + pits
        if target is not None:
            mean_gap[step] = float(np.mean(total[:, target] - total.min(axis=1)))

    positions = np.argsort(np.argsort(total, axis=1, kind="stable"), axis=1) + 1
    return positions, mean_gap


def simulate_race(
    drivers: list[DriverStateSim],
    n_simulations: int = 5000,
    laps_remaining: int = 20,
    pace_model=None,
    pit_model=None,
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
    positions, _ = _run(
        drivers,
        n_simulations,
        laps_remaining,
        pace_model,
        pit_model,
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


def _cliff_risk(
    target_compound: str,
    start_tyre_age: int,
    remaining_laps: int,
    pit_lap_offset: int | None,
    push_pace_delta_s: float,
) -> float:
    """Heuristic tyre cliff risk 0..1 from final stint length, compound and push."""
    comp = target_compound.upper()
    if pit_lap_offset is None:
        final_age = start_tyre_age + remaining_laps
    else:
        final_age = remaining_laps - pit_lap_offset - 1

    steps = ((22, 0.85), (18, 0.65), (14, 0.40), (10, 0.20))
    base = next((risk for age, risk in steps if final_age >= age), 0.08)
    base *= {"SOFT": 1.6, "MEDIUM": 1.2, "HARD": 0.75, "INTERMEDIATE": 0.9, "WET": 0.9}.get(
        comp, 1.0
    )
    if comp == "HARD" and push_pace_delta_s < -0.15 and final_age < 6:
        base += 0.10  # graining while pushing a cold hard tyre
    base -= push_pace_delta_s * 0.5
    return float(max(0.0, min(1.0, base)))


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
    pit_model=None,
    seed: int = 42,
    pit_loss_s: float = PIT_LOSS_S,
    features: pl.DataFrame | None = None,
    deadline: float | None = None,
) -> dict:
    """Compare one driver's scripted stop against the unscripted race.

    ``time_delta_s`` is the change in mean gap to the leader at the flag
    (negative is better). Both runs share a seed, so the difference is not noise.
    A ``target_pit_lap`` outside the remaining laps scripts no stop.
    """
    target = [d.driver_id for d in drivers].index(str(driver_number))
    offset = target_pit_lap - current_lap
    pit_offset = offset if 0 <= offset < remaining_laps else None
    compound = target_compound.upper()
    shared = (n_simulations, remaining_laps, pace_model, pit_model, features, seed, pit_loss_s)

    base_pos, base_gap = _run(drivers, *shared, deadline, target=target)
    new_pos, new_gap = _run(
        drivers,
        *shared,
        deadline,
        target=target,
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
        "time_delta_s": float(new_gap[-1] - base_gap[-1]),
        "win_prob_delta": float((new == 1).mean() - (base == 1).mean()),
        "cliff_risk": _cliff_risk(
            compound, drivers[target].tyre_age, remaining_laps, pit_offset, push_pace_delta_s
        ),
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
