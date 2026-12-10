# PitWall ML

F1 lap-time forecasting and race strategy tool. Pulls timing + telemetry data from OpenF1, trains a quantile LightGBM model, and streams predictions to a Next.js dashboard.

[![CI](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml/badge.svg)](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/ci.yml)
[![Deploy](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/arfaouiahmed1/PitWall-ML/actions/workflows/deploy-pages.yml)

**Demo:** https://arfaouiahmed1.github.io/PitWall-ML/

---

## What it does

- Predicts next clean lap time with 80% confidence intervals (q10/q50/q90) using LightGBM + conformal calibration
- Runs a Monte Carlo strategy simulator — pick a pit lap, compound, and push level, get a win probability delta
- Detects opponent undercut windows based on gap and tyre age
- Estimates safety car probability per lap using historical circuit rates
- Tracks 2025→2026 regulation drift (Wasserstein, KS, PSI) so the model knows when old data goes stale

The frontend replays historical race sessions at 20x speed through the same pipeline that live data would use, so it works without a paid F1 subscription.

## Stack

| Layer | Tech |
|---|---|
| Data ingestion | FastF1, OpenF1 API, Polars |
| Feature store | Polars point-in-time joins, Parquet |
| Models | LightGBM (quantile + point), CatBoost, conformal calibration |
| Serving | FastAPI, WebSockets |
| Frontend | Next.js 14, Tailwind |
| Observability | Prometheus, Grafana |
| Experiment tracking | MLflow |

## Results

<!-- results:start -->

### Final test: the last races of the calendar

Test races (never used for training, tuning or calibration): Las Vegas 2025, Qatar 2025, Abu Dhabi 2025. 2,710 laps, every lap whose next lap is a clean racing lap. Training used 43 earlier races. Seed 42. Commit `90e7cde`.

| Model | MAE (s) |
|---|---|
| Persistence (next lap = this lap) | 0.442 |
| Point LightGBM, absolute lap time | 0.742 |
| Hybrid (physics + quantile residual) | 0.381 |

The hybrid beats persistence by 13.8% (95% bootstrap interval of the MAE difference: -0.070 to -0.051 s, resampling laps). Its raw 80% interval covers 76.6% of laps. The conformal-calibrated quantile model covers 87.7% (target 80%).

| Test race | Laps | Persistence MAE (s) | Hybrid MAE (s) |
|---|---|---|---|
| Las Vegas 2025 | 726 | 0.382 | 0.335 |
| Qatar 2025 | 902 | 0.455 | 0.391 |
| Abu Dhabi 2025 | 1,082 | 0.472 | 0.404 |

Other heads on the same races: pit-stop AUC 0.849, tyre-life MAE 1.57 laps.

**Why not the old 0.30 s figure?** It scored only laps where the next lap differed from this one by under 2.5 s, a filter that uses the answer. On that subset the hybrid scores 0.263 s against 0.298 s for persistence (2,628 of 2,710 laps). It is reported here for comparison, not as the result.

### Unseen circuit: leave-one-Grand-Prix-out

Each circuit is held out (both seasons) and models train on the others. This tests transfer to a new track, not forecasting, so it ignores race order. 8 circuits, 15,192 test laps, all valid-target laps.

| Circuit | Laps | Persistence (ms) | Hybrid (ms) | Hybrid 80% coverage |
|---|---|---|---|---|
| Monza | 1,803 | 539.1 | 477.0 | 75.2% |
| Suzuka | 1,729 | 615.8 | 602.1 | 73.2% |
| Shanghai | 1,625 | 492.9 | 466.2 | 73.6% |
| Melbourne | 1,301 | 688.9 | 577.3 | 72.4% |
| Miami | 1,705 | 440.0 | 407.8 | 78.9% |
| Silverstone | 1,193 | 928.7 | 900.9 | 61.0% |
| Spa | 3,616 | 645.4 | 604.5 | 69.7% |
| Monaco | 2,220 | 667.3 | 620.3 | 55.3% |
| **Macro average** | | 627.3 | 582.0 | 69.9% |

<!-- results:end -->

### Model bakeoff
![model bakeoff](docs/img/bakeoff.png)

### Feature importance (SHAP)
![shap importance](docs/img/shap.png)

### LOFO ablation — what each feature group contributes
![feature ablation](docs/img/ablation.png)

### Subgroup MAE by compound and stint
![subgroup errors](docs/img/subgroups.png)

### Conformal calibration (CQR)
![calibration](docs/img/calibration.png)

### Lap time distributions by compound
![lap distributions](docs/img/lap_distributions.png)

## Getting started

```bash
# install
make bootstrap

# ingest data
python -m pitwall.ingest.cli --year 2024

# train
python -m pipelines.train --config configs/production.yaml --output-dir artifacts/candidate

# ablation
python -m pipelines.ablation --config configs/production.yaml

# serve API
uvicorn apps.api.pitwall_api.main:app --port 8000

# frontend
cd apps/web && npm install && npm run dev
```

Full stack with Prometheus + Grafana:

```bash
docker compose --profile monitoring up --build
```

- API docs: http://localhost:8000/docs
- Grafana: http://localhost:3001 (admin/admin)
- Prometheus: http://localhost:9090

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

## Project layout

```
src/pitwall/
  features/       feature engineering (pace, pit, tyre, weather joins)
  models/         LightGBM, CatBoost, opponent, safety car
  evaluation/     metrics, splits, conformal calibration
  monitoring/     Prometheus exporter, drift detection
  simulation/     Monte Carlo engine
apps/
  api/            FastAPI app
  web/            Next.js frontend
pipelines/
  train.py        model training + bakeoff ladder
  ablation.py     LOFO feature ablation
configs/
  base.yaml
  production.yaml
monitoring/
  alerts.yml      Prometheus alert rules
  grafana/        dashboard JSON
```

## Notebooks

Five notebooks in `notebooks/` — run them against the actual data to see how the pipeline works end to end.

| Notebook | What it covers |
|---|---|
| `01_data_exploration.ipynb` | Lap data quality, clean-lap filtering, compound & circuit analysis |
| `02_feature_engineering.ipynb` | Rolling anchors, hard-compound warmup, weather joins, correlations |
| `03_model_training_evaluation.ipynb` | Full bakeoff, residuals, calibration, subgroup errors |
| `04_strategy_simulation.ipynb` | Monte Carlo engine, pit-window sweeps, undercut modeling |
| `05_drift_mlops.ipynb` | 2024→2025 drift (KS, Wasserstein, PSI), promotion gates |

```bash
cd notebooks
jupyter lab
```

## Tests

```bash
make test-all   # unit + leakage + integration + replay
make lint       # ruff check + format
```

## License

MIT