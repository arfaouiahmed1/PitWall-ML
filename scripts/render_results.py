#!/usr/bin/env python3
"""Render docs/RESULTS.md and the README results block from results/*.json.

No number is typed by hand: every figure below is read from a JSON that
`make reproduce` wrote. `--check` exits non-zero when the files on disk differ
from what the JSON would render, which is how CI catches a stale README.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
START, END = "<!-- results:start -->", "<!-- results:end -->"


def _load(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


def _race(session_id: str) -> str:
    season, _, rest = session_id.partition("_")
    return f"{rest.removesuffix('_R').removesuffix(' Grand Prix')} {season}"


def render() -> str:
    report, train, logo = (
        _load("report.json"),
        _load("metrics.json"),
        _load("benchmark_generality.json"),
    )
    m = report["metrics"]
    wear = _load("degradation.json")
    check = wear["held_out_check"]
    races = ", ".join(_race(s) for s in report["split"]["test"])
    gain = 1 - m["hybrid_mae_s"] / m["persistence_mae_s"]
    lo, hi = m["hybrid_minus_persistence_mae_95ci_s"]
    out = [
        "### Final test: the last races of the calendar",
        "",
        f"Test races (never used for training, tuning or calibration): {races}. "
        f"{report['n_test_laps']:,} laps, every racing lap with a next lap, "
        "chosen using only what is known when the prediction is made. "
        f"Training used {report['split']['n_train_races']} earlier races. Seed {report['seed']}. "
        f"Commit `{report['git_sha'][:7]}`.",
        "",
        "| Model | MAE (s) |",
        "|---|---|",
        f"| Persistence (next lap = this lap) | {m['persistence_mae_s']:.3f} |",
        f"| Point LightGBM, absolute lap time | {m['point_lgbm_mae_s']:.3f} |",
        f"| Hybrid (physics + quantile residual) | {m['hybrid_mae_s']:.3f} |",
        "",
        f"The hybrid beats persistence by {gain:.1%} "
        f"(95% bootstrap interval of the MAE difference: {lo:+.3f} to {hi:+.3f} s, resampling laps). "
        f"Its raw 80% interval covers {m['hybrid_coverage_80_raw']:.1%} of laps. "
        f"The conformal-calibrated quantile model covers {train['coverage_80_calibrated']:.1%} (target 80%).",
        "",
        f"On the typical lap the two tie: median error {m['hybrid_median_abs_s']:.3f} s for the hybrid, "
        f"{m['persistence_median_abs_s']:.3f} s for persistence. The gain comes from the unusual laps.",
        "",
        f"Keeping only laps whose next lap also turned out clean (hindsight, {m['clean_next_lap_n']:,} laps): "
        f"hybrid {m['clean_next_lap_hybrid_mae_s']:.3f} s, persistence {m['clean_next_lap_persistence_mae_s']:.3f} s.",
        "",
        "| Test race | Laps | Persistence MAE (s) | Hybrid MAE (s) |",
        "|---|---|---|---|",
    ]
    for sid, r in report["per_test_race"].items():
        out.append(
            f"| {_race(sid)} | {r['n']:,} | {r['persistence_mae_s']:.3f} | {r['hybrid_mae_s']:.3f} |"
        )
    out += [
        "",
        f"Other heads on the same races: pit-stop AUC {train['pit_auc']:.3f}, "
        f"tyre-degradation MAE {train['tyre_mae']:.2f} s.",
        "",
        "**Why not the old 0.30 s figure?** It scored only laps where the next lap differed from "
        f"this one by under 2.5 s, a filter that uses the answer. On that subset the hybrid scores "
        f"{m['hybrid_filtered_mae_s']:.3f} s against {m['persistence_filtered_mae_s']:.3f} s for persistence "
        f"({m['hybrid_filtered_n']:,} of {report['n_test_laps']:,} laps). It is reported here for comparison, not as the result.",
        "",
        "### Tyre wear",
        "",
        "Fitted per race with driver and lap effects, median over training races: "
        + ", ".join(f"{c.lower()} {v['wear_s_per_lap']:.3f}" for c, v in wear["compounds"].items())
        + " s per lap of tyre age. Forecasting a lap "
        f"{check['horizon_laps']} laps ahead in the same stint on the test races "
        f"({check['n_pairs']:,} pairs): {check['mae_with_wear_s']:.3f} s with wear, "
        f"{check['mae_lap_trend_only_s']:.3f} s with the per-lap trend alone, "
        f"{check['mae_same_as_now_s']:.3f} s assuming no change. The strategy simulator uses these.",
        "",
        "### Unseen circuit: leave-one-Grand-Prix-out",
        "",
        "Each circuit is held out (both seasons) and models train on the others. This tests "
        "transfer to a new track, not forecasting, so it ignores race order. "
        f"{logo['circuits_evaluated']} circuits, {logo['total_test_laps']:,} test laps, every racing lap with a next lap.",
        "",
        "| Circuit | Laps | Persistence (ms) | Hybrid (ms) | Hybrid 80% coverage |",
        "|---|---|---|---|---|",
    ]
    for c in logo["circuit_results"]:
        mm = c["models"]
        out.append(
            f"| {c['circuit']} | {c['test_laps']:,} | {mm['LastLapBaseline']['mae_ms']:.1f} | "
            f"{mm['HybridPaceModel']['mae_ms']:.1f} | {mm['HybridPaceModel']['coverage_80']:.1f}% |"
        )
    ma = logo["macro_averages"]
    out.append(
        f"| **Macro average** | | {ma['LastLap_mae_ms']:.1f} | {ma['Hybrid_mae_ms']:.1f} | {ma['Hybrid_coverage_80_pct']:.1f}% |"
    )
    return "\n".join(out) + "\n"


def web_results() -> str:
    """The figures the Accuracy page shows, so the site never carries typed numbers."""
    report, train = _load("report.json"), _load("metrics.json")
    keys = (
        "hybrid_mae_s",
        "persistence_mae_s",
        "hybrid_median_abs_s",
        "hybrid_coverage_80_raw",
    )
    wear = _load("degradation.json")
    data = {key: report["metrics"][key] for key in keys} | {
        "tyre_wear": {c: v["wear_s_per_lap"] for c, v in wear["compounds"].items()},
        "wear_check": wear["held_out_check"],
        "n_test_laps": report["n_test_laps"],
        "coverage_80_calibrated": train["coverage_80_calibrated"],
        "races": [{"name": _race(sid), **r} for sid, r in report["per_test_race"].items()],
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _splice(readme: str, block: str) -> str:
    head, sep, rest = readme.partition(START)
    if not sep or END not in rest:
        raise SystemExit(f"README needs the markers {START} and {END}")
    return f"{head}{START}\n\n{block}\n{END}{rest.partition(END)[2]}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if files differ from the JSON")
    args = parser.parse_args()

    block = render()
    readme_path, results_md = ROOT / "README.md", ROOT / "docs" / "RESULTS.md"
    new_readme = _splice(readme_path.read_text(encoding="utf-8"), block)
    web_path = ROOT / "apps" / "web" / "lib" / "results.json"
    new_web = web_results()
    new_results = "# Results\n\nGenerated by `make reproduce`. Do not edit.\n\n" + block

    if args.check:
        stale = [
            p.name
            for p, new in (
                (readme_path, new_readme),
                (results_md, new_results),
                (web_path, new_web),
            )
            if not p.exists() or p.read_text(encoding="utf-8") != new
        ]
        if stale:
            print(f"stale: {', '.join(stale)}; run `make reproduce`", file=sys.stderr)
            return 1
        return 0
    readme_path.write_text(new_readme, encoding="utf-8")
    results_md.write_text(new_results, encoding="utf-8")
    web_path.write_text(new_web, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
