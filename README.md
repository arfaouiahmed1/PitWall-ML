# PitWall ML

Next-lap time forecasting for Formula 1 races, with 80% intervals, served by a FastAPI backend and a Next.js dashboard that replays past races.

[![CI](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml/badge.svg)](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml)

Demo: https://arfaouiahmed1.github.io/PitWall-ML/

## What it predicts

Given the laps so far, the model predicts the time of the driver's next clean lap. It adds a physics term (fuel burn, tyre wear by compound) to a LightGBM model of the residual, and wraps the result in quantile intervals. Separate heads predict pit stops and tyre life. A Monte Carlo simulator compares pit strategies.

The data is 48 Grand Prix races from the 2024 and 2025 seasons, tracked in `data/bronze`.

## Results

Every number below is rendered from `results/*.json` by `scripts/render_results.py`. Nothing is typed by hand, and CI fails if the README and the JSON disagree.

<!-- results:start -->

### Final test: the last races of the calendar

Test races (never used for training, tuning or calibration): Las Vegas 2025, Qatar 2025, Abu Dhabi 2025. 2,710 laps, every lap whose next lap is a clean racing lap. Training used 43 earlier races. Seed 42. Commit `82e7617`.

| Model | MAE (s) |
|---|---|
| Persistence (next lap = this lap) | 0.442 |
| Point LightGBM, absolute lap time | 0.779 |
| Hybrid (physics + quantile residual) | 0.419 |

The hybrid beats persistence by 5.3% (95% bootstrap interval of the MAE difference: -0.031 to -0.015 s, resampling laps). Its raw 80% interval covers 76.0% of laps. The conformal-calibrated quantile model covers 85.0% (target 80%).

| Test race | Laps | Persistence MAE (s) | Hybrid MAE (s) |
|---|---|---|---|
| Las Vegas 2025 | 726 | 0.382 | 0.385 |
| Qatar 2025 | 902 | 0.455 | 0.414 |
| Abu Dhabi 2025 | 1,082 | 0.472 | 0.447 |

Other heads on the same races: pit-stop AUC 0.849, tyre-life MAE 1.57 laps.

**Why not the old 0.30 s figure?** It scored only laps where the next lap differed from this one by under 2.5 s, a filter that uses the answer. On that subset the hybrid scores 0.288 s against 0.298 s for persistence (2,628 of 2,710 laps). It is reported here for comparison, not as the result.

### Unseen circuit: leave-one-Grand-Prix-out

Each circuit is held out (both seasons) and models train on the others. This tests transfer to a new track, not forecasting, so it ignores race order. 8 circuits, 15,192 test laps, all valid-target laps.

| Circuit | Laps | Persistence (ms) | Hybrid (ms) | Hybrid 80% coverage |
|---|---|---|---|---|
| Monza | 1,803 | 539.1 | 496.1 | 75.8% |
| Suzuka | 1,729 | 615.8 | 586.0 | 73.0% |
| Shanghai | 1,625 | 492.9 | 473.5 | 72.0% |
| Melbourne | 1,301 | 688.9 | 605.8 | 75.9% |
| Miami | 1,705 | 440.0 | 400.7 | 79.4% |
| Silverstone | 1,193 | 928.7 | 903.0 | 61.8% |
| Spa | 3,616 | 645.4 | 606.8 | 70.8% |
| Monaco | 2,220 | 667.3 | 635.0 | 52.7% |
| **Macro average** | | 627.3 | 588.4 | 70.2% |

<!-- results:end -->

### What these numbers do not show

- The final test is three races from one season. A different set of races could rank the models differently.
- The persistence baseline is hard to beat on a short horizon. The hybrid's gain over it is real but modest, and the plain point model does not beat it.
- Interval coverage is below the 80% target on unseen circuits.
- Leave-one-GP-out ignores race order on purpose. It measures transfer to a new track, not forecasting.
- The 2026 season is not evaluated here. The repo holds only a few 2026 events, mostly testing.
- Earlier versions of this README reported a lower error on a subset chosen using the answer. See the note under the first table.

## Reproduce

```bash
pip install -e ".[dev]"
python scripts/reproduce.py     # silver lake, train, evaluate, benchmark, render (CPU, minutes)
python scripts/render_results.py --check
```

Training is seeded, and two runs produced identical metrics apart from a latency timer. Race order comes from `configs/season_schedule.json`, because the lap data carries no usable timestamps. Features use only past laps, and `tests/leakage` checks that.

## Run it

```bash
uvicorn apps.api.pitwall_api.main:app --port 8000
cd apps/web && npm ci && npm run dev
docker compose --profile monitoring up --build   # API, Prometheus, Grafana
```

## API

```
GET  /health                  service status + model version
GET  /predictions/pace        q10/q50/q90 lap forecasts for all drivers
GET  /predictions/pit         pit hazard probabilities (1-lap, 3-lap)
POST /whatif                  strategy scenario — returns position dist + time delta
GET  /monitoring/drift        feature drift metrics
ws   /ws/race?speed=5x        live race event stream
```

`POST /whatif` example:

```bash
curl -X POST http://localhost:8000/whatif \
  -H "Content-Type: application/json" \
  -d '{"driver_number": 4, "target_pit_lap": 24, "target_compound": "HARD", "push_pace_delta_s": -0.2, "remaining_laps": 30, "current_lap": 20}'
```

## Layout

```
src/pitwall/     features, models, evaluation, monitoring, simulation
apps/api         FastAPI service
apps/web         Next.js dashboard
pipelines/       train.py, evaluate.py, benchmark_gp_generality.py
scripts/         reproduce.py, render_results.py, compare_results.py
configs/         base.yaml, evaluation.yaml, season_schedule.json
results/         JSON behind every published number
```

## Release

Pushing a tag `vX.Y.Z` runs the tests, publishes the API image to GitHub Container Registry and asks the host to pull that exact image. Pull requests rebuild the results and fail if a published number moves. Details in [docs/DEPLOY.md](docs/DEPLOY.md).

## License

MIT
