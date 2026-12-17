"use client";

import { useEffect, useState } from "react";
import { LineChart } from "@/components/race/LineChart";
import { API_URL, fetchJson } from "@/lib/api";
import { lapTime, type Trace } from "@/lib/race";

/** Room above the usual pace, in seconds, before a slow lap leaves the chart. */
const HEADROOM = 1;

export function LapTrace({ replayId, driver, name, lap }: { replayId: string; driver: number; name: string; lap: number }) {
  const [trace, setTrace] = useState<Trace | null>(null);

  useEffect(() => {
    let stale = false;
    setTrace(null);
    fetchJson<Trace>(`${API_URL}/race/trace?replay_id=${encodeURIComponent(replayId)}&driver=${driver}`).then((data) => {
      if (!stale) setTrace(data);
    });
    return () => {
      stale = true;
    };
  }, [replayId, driver]);

  if (!trace) return <p className="h-48 text-sm text-muted">Loading {name}&rsquo;s laps…</p>;

  const actual = trace.laps.map((l) => ({ x: l.lap, y: l.lap <= lap ? l.actual : null }));
  const ahead = trace.laps.filter((l) => l.lap <= lap + 1 && l.q50 != null);
  const seen = actual.flatMap((p) => (p.y == null ? [] : [p.y])).sort((a, b) => a - b);
  if (seen.length === 0) return null;
  const domain: [number, number] = [seen[0] - 0.3, seen[Math.floor(seen.length * 0.9)] + HEADROOM];

  return (
    <figure>
      <LineChart
        title={`${name}: lap times and the forecast made a lap earlier for each`}
        lastX={trace.total_laps ?? trace.laps.length}
        domain={domain}
        format={lapTime}
        band={ahead.map((l) => ({ x: l.lap, low: l.q10!, high: l.q90! }))}
        series={[
          { label: "forecast", points: ahead.map((l) => ({ x: l.lap, y: l.q50 })), className: "stroke-forecast", dashed: true },
          { label: "actual", points: actual, className: "stroke-ink" },
        ]}
      />
      <figcaption className="flex flex-wrap justify-between gap-x-6 text-sm text-muted">
        <span>Solid: {name}&rsquo;s laps. Dashed: the forecast made one lap earlier, with its 80% range.</span>
        {trace.mean_miss_s != null && trace.repeat_last_miss_s != null && (
          <span>
            Whole race, average miss {trace.mean_miss_s.toFixed(2)} s against {trace.repeat_last_miss_s.toFixed(2)} s for repeating the last lap.
            {trace.held_out ? " The model never trained on this race." : " This race was in the training data."}
          </span>
        )}
      </figcaption>
    </figure>
  );
}
