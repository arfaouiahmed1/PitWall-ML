#!/usr/bin/env python3
"""Save one held-out race as static files, so the hosted site works without a backend.

Every value comes from the same API the live site calls. Run after retraining:
``python scripts/export_demo.py``.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "apps" / "api")]

from fastapi.testclient import TestClient  # noqa: E402
from pitwall_api.main import app  # noqa: E402

OUTPUT = ROOT / "apps" / "web" / "public" / "demo"
# The strategy page offers these decision laps and stop delays in the demo.
DECISION_LAPS = (10, 20, 30, 40)
STOP_AFTER = (0, 4, 8)
SIMULATIONS = 200


def main() -> None:
    shutil.rmtree(OUTPUT, ignore_errors=True)
    OUTPUT.mkdir(parents=True)

    def save(name: str, data: object) -> None:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        (OUTPUT / f"{name}.json").write_text(text + "\n", encoding="utf-8")

    with TestClient(app) as client:

        def get(path: str, **params) -> dict:
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()

        sessions = [s for s in client.get("/race/sessions").json() if s["available"]]
        races = sorted(
            (s for s in sessions if s["session_type"] == "R"),
            key=lambda s: s["season"] or 0,
            reverse=True,
        )
        for session in races:
            first = get("/race/tower", replay_id=session["id"], lap=1)["rows"][0]
            driver = first["driver_number"]
            if get("/race/trace", replay_id=session["id"], driver=driver)["held_out"]:
                break
        else:
            raise SystemExit("no held-out race among the recordings")

        replay_id = session["id"]
        total = get("/race/tower", replay_id=replay_id, lap=1)["total_laps"]
        drivers: set[int] = set()
        for lap in range(1, total + 1):
            tower = get("/race/tower", replay_id=replay_id, lap=lap)
            drivers.update(r["driver_number"] for r in tower["rows"])
            save(f"tower-{lap}", tower)
        for driver in sorted(drivers):
            response = client.get("/race/trace", params={"replay_id": replay_id, "driver": driver})
            if response.status_code == 200:
                save(f"trace-{driver}", response.json())

        for lap in (n for n in DECISION_LAPS if n < total):
            running = [
                r for r in get("/race/tower", replay_id=replay_id, lap=lap)["rows"] if r["running"]
            ]
            answers = {}
            for row in running:
                stops = [a for a in STOP_AFTER if lap + a < total]
                for after in [*stops, None] if (row["stint_no"] or 1) > 1 else stops:
                    response = client.post(
                        "/whatif",
                        json={
                            "replay_id": replay_id,
                            "driver_number": row["driver_number"],
                            "current_lap": lap,
                            "target_pit_lap": total + 1 if after is None else lap + after,
                            "remaining_laps": total - lap,
                            "simulations": SIMULATIONS,
                        },
                    )
                    response.raise_for_status()
                    answers[f"{row['driver_number']}-{'none' if after is None else after}"] = (
                        response.json()
                    )
            save(f"whatif-{lap}", answers)
            print(f"lap {lap}: {len(answers)} stops simulated", flush=True)

        laps = [n for n in DECISION_LAPS if n < total]
        save("index", {"session": session, "decision_laps": laps})
    print(f"saved {replay_id} to {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
