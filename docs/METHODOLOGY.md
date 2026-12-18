# Methodology & Model Architecture

PitWall ML evolves across systematic iterations. This document captures what was tried, why it failed or succeeded, and how the models achieve sub-second precision across diverse circuits.

---

## 1. The Core Modeling Problem: Target Formulation

### Why Absolute Lap Time ($y_{t+1}$) Fails
Initially, PitWall ML predicted absolute lap times directly:
$$\hat{y}_{t+1} \approx 84.512\text{ s}$$

This created an artificial error ceiling of **$\approx 1.4\text{s}$ ($1,400\text{ms}$)** due to two structural issues:
1. **Tree Leaf Quantization**: Decision trees (LightGBM/CatBoost) partition feature space into orthogonal hyperplanes and assign a constant scalar to each leaf. If a leaf outputs $84.250\text{s}$ and the actual lap is $84.600\text{s}$, the error is already $350\text{ms}$ purely from discretization.
2. **Cross-Circuit Contamination**: When trained across Monaco ($74\text{s}$), Monza ($83\text{s}$), and Spa ($105\text{s}$), an absolute model spends most of its capacity fitting track baselines rather than tyre degradation. When evaluated on an unseen circuit in Leave-One-GP-Out testing, the absolute model failed with **$5,536\text{ms}$ ($5.5\text{s}$) MAE**.

Crucially, the trivial baseline `LastLapBaseline` ($y_{t+1} = y_t$) had an MAE of **$0.381\text{s}$ ($381\text{ms}$)**, outperforming the full absolute tree model.

### The Architectural Shift: Delta / Residual Modeling
Instead of predicting absolute lap times from scratch, we model the **lap-to-lap pace delta**:
$$\Delta_{t+1} = y_{t+1} - y_t$$
$$\hat{y}_{t+1} = y_t + \hat{\Delta}_{\text{model}}$$

* **Absolute lap time variance**: $\sigma \approx 3.50\text{s}$ (Monaco $74\text{s}$ to Spa $105\text{s}$; fuel loads $100\text{kg}$ to $5\text{kg}$).
* **Lap-to-lap delta variance**: $\sigma \approx 0.25\text{s}$ (IQR = $0.50\text{s}$; fuel burn $-0.033\text{s}$, tyre wear $+0.05\text{s}$).

Because fuel mass burn-off and tyre wear curves are physical invariants across all tracks, the delta formulation immediately dropped error from **$1,424\text{ms} \to 313.9\text{ms}$ ($78\%$ error reduction)**.

---

## 2. Sector Momentum Propagation

Corner exit speed directly determines straight-line speed into the next sector:
- A bad exit in Sector 1 lowers intermediate boundary speed `SpeedI1`, carrying a deficit across the entire S2 straight.
- A bad exit in Sector 3 lowers finish line speed `SpeedFL`, penalizing Sector 1 on the *next* lap.

The feature store extracts intermediate speed traps from free timing data:
* `speed_fl_delta`: Finish line exit speed delta into next lap's Sector 1.
* `speed_i1_delta`: S1 exit speed delta into Sector 2 acceleration zone.
* `speed_i2_delta`: S2 exit speed delta into Sector 3.
* `s1_delta`, `s2_delta`, `s3_delta`: Sector split offsets from session medians.

Feature importance analysis confirmed these are the highest-gain predictors alongside fuel mass burn.

---

## 3. Two-Stage Hybrid Estimator (`HybridPaceModel`)

To push toward the physical noise floor of motorsport ($\approx 100\text{ms}$–$200\text{ms}$), we decoupled deterministic physics from stochastic machine learning:

```
[Lap t State] ──▶ [Stage 1: Deterministic Physics] ──▶ Δ_physics (± 0.05s)
                    • Fuel burn-off: -0.033s / lap
                    • Compound deg polynomial
                    • Hard warmup penalty
                        │
                        ▼
                  [Stage 2: Quantile LightGBM]      ──▶ ε_ML (± 150ms - 250ms)
                    • Predicts residual:
                      ε = Δ_actual - Δ_physics
                        │
                        ▼
                  y_pred = y_t + Δ_physics + ε_ML
                    (error figures: see RESULTS.md)
```

1. **Stage 1 (Deterministic Physics)**:
   $$\Delta_{\text{physics}} = -\alpha_{\text{fuel}} + \beta_{\text{compound}}(\text{tyre\_age})$$
   - Fuel burn effect: $\alpha = 0.033\text{ s/lap}$ ($1.6\text{kg/lap} \times 0.03\text{s} / 10\text{kg}$).
   - Compound degradation rates ($\beta$): Soft $0.055\text{ s/lap}$, Medium $0.028\text{ s/lap}$, Hard $0.014\text{ s/lap}$.
   - Hard tyre graining penalty: $+0.12\text{ s/lap}$ on laps $\le 3$.
2. **Stage 2 (Quantile Residual ML)**:
   The residual $\epsilon = \Delta_{\text{actual}} - \Delta_{\text{physics}}$ is zero-centered with collapsed variance ($\sigma < 0.22\text{s}$). Quantile LightGBM fits on this residual to output prediction intervals ($q_{10}, q_{50}, q_{90}$).

---

## Strategy simulator

The simulator does not use the physics rates above. It takes one next-lap forecast per car, then moves it with wear and compound pace measured by `pipelines/degradation.py`: a regression per training race with driver and lap effects, so fuel and track state do not pose as tyre wear. The held-out check is in [RESULTS.md](RESULTS.md). Rivals that have not stopped yet stop once, at a typical stint length with a few laps of scatter, pit loss is a flat 22 s and overtaking is not modelled, so read finishing positions as a comparison between stops, not a prediction.

## Pit probability

The classifier up-weights pit laps in training. The served probability divides that weight out of the odds, so that "20%" means about one time in five; without it the figure was several times too high.

---

## 4. Evaluation protocol

Two tests, both regenerated by `python scripts/reproduce.py` into `results/` and rendered in [RESULTS.md](RESULTS.md):

- **Final test (forecasting).** Races are ordered by `(season, round)` from `configs/season_schedule.json` and the last three are held out. Lap data has no usable timestamps, so the calendar is the only source of order. Training, validation and the interval calibration use earlier races only.
- **Leave-one-GP-out (transfer).** One circuit, both seasons, is held out and the models train on the rest. Race order is ignored on purpose.

Both score every racing lap that has a next lap, chosen using only what is known when the prediction is made, and compare against persistence (next lap = this lap). Training is stricter and drops laps followed by a pit stop, a neutralisation or an outlier; scoring that way uses hindsight, so it is only reported alongside. Filtering test laps on the size of the next lap's change is not done: it uses the label to pick the rows, and an earlier version of this project did exactly that.

---

## 5. Clean-Lap Filtering & Stint-Start Target Hygiene

Raw F1 lap times have $3.5\times$ the variance of clean racing laps. The `is_valid_training_lap` filter excludes:
- Standing starts (Lap 1)
- Pit in-laps and out-laps
- Safety Car / VSC / Red Flag periods

### Stint-Start Outlier Fallback Guard
When `rolling_median_5` is null (Laps 1–4 of a stint), the standard $1.07\times$ rolling outlier trim cannot fire. A fallback guard was implemented in `src/pitwall/features/pace.py`:
```python
outlier_next = (med.is_not_null() & (sci > _TARGET_OUTLIER_FACTOR * med)) | (
    med.is_null() & (sci > 1.25 * pl.col("lap_time_s") + 10.0)
)
```
This prevents safety-car crossover laps ($145\text{s}$–$163\text{s}$) from contaminating early stint targets, resolving the $8\text{s}$ Soft MAE anomaly at Monza.

---

## 6. What's Next
- **Dynamic Wind Vector Correction**: High-speed cornering at Silverstone and Spa exhibits strong yaw-angle sensitivity; integrating real-time anemometer vectors from OpenF1 weather will help close the Silverstone variance.
- **Real-Time Tyre Temperature Modeling**: Incorporating brake-disc infrared and carcass thermal estimates from telemetry to predict graining onset before pace drop-off occurs.
