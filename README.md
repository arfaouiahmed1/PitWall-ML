# PitWall ML

Next-lap time forecasting for Formula 1 races, with 80% intervals, served by a FastAPI backend and a Next.js dashboard that replays past races.

[![CI](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml/badge.svg)](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml)

Demo: https://arfaouiahmed1.github.io/PitWall-ML/

## What it predicts

Given the laps so far, the model predicts the time of the driver's next clean lap. It adds a physics term (fuel burn, tyre wear by compound) to a LightGBM model of the residual, and wraps the result in quantile intervals. Separate heads predict pit stops and tyre life. A Monte Carlo simulator compares pit stops, using tyre wear measured from past races.

The data is 48 Grand Prix races from the 2024 and 2025 seasons, tracked in `data/bronze`.

## Results

Every number below is rendered from `results/*.json` by `scripts/render_results.py`. Nothing is typed by hand, and CI fails if the README and the JSON disagree.

<!-- results:start -->

### Final test: the last races of the calendar

Test races (never used for training, tuning or calibration): Las Vegas 2025, Qatar 2025, Abu Dhabi 2025. 2,748 laps, every racing lap with a next lap, chosen using only what is known when the prediction is made. Training used 43 earlier races. Seed 42. Commit `88fe3d8`.

| Model | MAE (s) |
|---|---|
| Persistence (next lap = this lap) | 0.677 |
| Point LightGBM, absolute lap time | 1.045 |
| Hybrid (physics + quantile residual) | 0.652 |

The hybrid beats persistence by 3.6% (95% bootstrap interval of the MAE difference: -0.033 to -0.017 s, resampling laps). Its raw 80% interval covers 75.8% of laps. The conformal-calibrated quantile model covers 87.7% (target 80%).

On the typical lap the two tie: median error 0.205 s for the hybrid, 0.203 s for persistence. The gain comes from the unusual laps.

Keeping only laps whose next lap also turned out clean (hindsight, 2,710 laps): hybrid 0.417 s, persistence 0.442 s.

| Test race | Laps | Persistence MAE (s) | Hybrid MAE (s) |
|---|---|---|---|
| Las Vegas 2025 | 743 | 0.721 | 0.721 |
| Qatar 2025 | 923 | 0.881 | 0.838 |
| Abu Dhabi 2025 | 1,082 | 0.472 | 0.446 |

Other heads on the same races: pit-stop AUC 0.849, tyre-degradation MAE 1.56 s.

**Why not the old 0.30 s figure?** It scored only laps where the next lap differed from this one by under 2.5 s, a filter that uses the answer. On that subset the hybrid scores 0.287 s against 0.298 s for persistence (2,631 of 2,748 laps). It is reported here for comparison, not as the result.

### Tyre wear

Fitted per race with driver and lap effects, median over training races: soft 0.078, medium 0.057, hard 0.042 s per lap of tyre age. Forecasting a lap 10 laps ahead in the same stint on the test races (1,465 pairs): 0.572 s with wear, 0.646 s with the per-lap trend alone, 0.607 s assuming no change. The strategy simulator uses these.

### Unseen circuit: leave-one-Grand-Prix-out

Each circuit is held out (both seasons) and models train on the others. This tests transfer to a new track, not forecasting, so it ignores race order. 8 circuits, 15,665 test laps, every racing lap with a next lap.

| Circuit | Laps | Persistence (ms) | Hybrid (ms) | Hybrid 80% coverage |
|---|---|---|---|---|
| Monza | 1,825 | 576.3 | 532.9 | 75.4% |
| Suzuka | 1,745 | 642.9 | 613.2 | 72.8% |
| Shanghai | 1,671 | 492.9 | 476.0 | 71.8% |
| Melbourne | 1,402 | 1895.0 | 1833.3 | 70.8% |
| Miami | 1,777 | 1026.3 | 991.1 | 76.4% |
| Silverstone | 1,276 | 1241.8 | 1244.7 | 58.8% |
| Spa | 3,656 | 727.8 | 689.7 | 70.4% |
| Monaco | 2,313 | 979.7 | 948.0 | 51.1% |
| **Macro average** | | 947.8 | 916.1 | 68.4% |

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
