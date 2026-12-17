"use client";

import { useEffect, useState } from "react";
import { LineChart } from "@/components/race/LineChart";
import { Portrait } from "@/components/race/Portrait";
import { API_URL, fetchJson } from "@/lib/api";
import { postJson } from "@/lib/fetcher";
import { defaultRace, driverName, type Session, type Tower } from "@/lib/race";

type WhatIf = {
  baseline_position_dist: Record<string, number>;
  re_entry_position_dist: Record<string, number>;
  baseline_expected_position: number;
  whatif_expected_position: number;
  time_delta_s: number;
  baseline_win_prob: number;
  whatif_win_prob: number;
  cliff_risk: number;
  n_simulations: number;
  gap_trajectory: { lap: number; baseline: number; whatif: number }[];
};

const COMPOUNDS = ["SOFT", "MEDIUM", "HARD"];
const SIMULATIONS = 500;
const START = { lap: 20, stopAfter: 4 };
const percent = (p: number) => `${Math.round(p * 100)}%`;
const field = "mt-1 w-full rounded border border-line bg-surface px-3 py-2 font-display text-lg";

export default function StrategyPage() {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [replayId, setReplayId] = useState("");
  const [driver, setDriver] = useState<number | null>(null);
  const [lap, setLap] = useState(START.lap);
  const [pitLap, setPitLap] = useState(START.lap + START.stopAfter);
  const [compound, setCompound] = useState("HARD");
  const [push, setPush] = useState(0);
  const [tower, setTower] = useState<Tower | null>(null);
  const [result, setResult] = useState<WhatIf | null>(null);
  const [status, setStatus] = useState<"idle" | "running" | "failed">("idle");

  // Read the deep link from the race page once, without useSearchParams (static export).
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const atLap = Number(query.get("lap")) || START.lap;
    setLap(atLap);
    setPitLap(atLap + START.stopAfter);
    setDriver(Number(query.get("driver")) || null);
    fetchJson<Session[]>(`${API_URL}/race/sessions`).then((list) => {
      const timed = (list ?? []).filter((s) => s.available);
      setSessions(timed);
      setReplayId(timed.find((s) => s.id === query.get("replay"))?.id ?? defaultRace(timed)?.id ?? "");
    });
  }, []);

  useEffect(() => {
    setResult(null);
    if (!replayId) return;
    let stale = false;
    fetchJson<Tower>(`${API_URL}/race/tower?replay_id=${encodeURIComponent(replayId)}&lap=${lap}`).then((data) => {
      if (!stale) setTower(data);
    });
    return () => {
      stale = true;
    };
  }, [replayId, lap]);

  const rows = tower?.rows.filter((r) => r.running) ?? [];
  const row = rows.find((r) => r.driver_number === driver) ?? rows[0];
  const lastLap = tower?.total_laps ?? lap + 1;
  const remaining = Math.max(1, lastLap - lap);
  const stop = Math.min(Math.max(pitLap, lap + 1), lastLap);

  const simulate = async () => {
    if (!row) return;
    setStatus("running");
    const data = await postJson<WhatIf>(`${API_URL}/whatif`, {
      replay_id: replayId,
      driver_number: row.driver_number,
      current_lap: lap,
      target_pit_lap: stop,
      target_compound: compound,
      push_pace_delta_s: push,
      remaining_laps: remaining,
      simulations: SIMULATIONS,
    });
    setResult(data);
    setStatus(data ? "idle" : "failed");
  };

  const positions = result ? [...new Set([...Object.keys(result.baseline_position_dist), ...Object.keys(result.re_entry_position_dist)])].map(Number).sort((a, b) => a - b) : [];
  const gaps = result ? result.gap_trajectory.flatMap((g) => [g.baseline, g.whatif]) : [];

  return (
    <div className="grid gap-8 md:grid-cols-[18rem_minmax(0,1fr)]">
      <form
        className="space-y-4 text-sm text-muted"
        onSubmit={(e) => {
          e.preventDefault();
          simulate();
        }}
      >
        <h1 className="font-display text-2xl font-semibold text-ink">What if they pit?</h1>
        <label className="block">
          Race
          <select className={`${field} text-ink`} value={replayId} onChange={(e) => setReplayId(e.target.value)}>
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          Driver
          <span className="flex items-center gap-3">
            <Portrait code={row?.code ?? null} team={row?.team ?? null} size={44} />
            <select className={`${field} text-ink`} value={row?.driver_number ?? ""} onChange={(e) => { setDriver(Number(e.target.value)); setResult(null); }}>
              {rows.map((r) => (
                <option key={r.driver_number} value={r.driver_number}>
                  P{r.position} {driverName(r)}
                </option>
              ))}
            </select>
          </span>
        </label>
        <label className="block">
          Decide on lap <b className="text-ink">{lap}</b>
          <input type="range" min={2} max={Math.max(2, lastLap - 1)} value={lap} onChange={(e) => setLap(Number(e.target.value))} className="w-full" />
        </label>
        <label className="block">
          Pit on lap <b className="text-ink">{stop}</b>
          <input type="range" min={lap + 1} max={lastLap} value={stop} onChange={(e) => setPitLap(Number(e.target.value))} className="w-full" />
        </label>
        <label className="block">
          New tyre
          <select className={`${field} text-ink`} value={compound} onChange={(e) => setCompound(e.target.value)}>
            {COMPOUNDS.map((c) => (
              <option key={c} value={c}>
                {c.toLowerCase()}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          Pace change per lap <b className="text-ink">{push > 0 ? "+" : ""}{push.toFixed(2)} s</b> (minus is pushing)
          <input type="range" min={-0.5} max={0.5} step={0.05} value={push} onChange={(e) => setPush(Number(e.target.value))} className="w-full" />
        </label>
        <button type="submit" disabled={!row || status === "running"} className="w-full rounded bg-forecast py-2.5 font-semibold text-surface disabled:opacity-60">
          {status === "running" ? "Simulating…" : "Simulate"}
        </button>
        {status === "failed" && <p className="text-danger">The simulation did not run. Check the API has a model loaded, then try again.</p>}
      </form>

      {result && row ? (
        <div className="space-y-8" aria-live="polite">
          <dl className="flex flex-wrap gap-x-12 gap-y-4">
            <div>
              <dt className="text-sm text-muted">Expected finish</dt>
              <dd className="font-display text-4xl tabular-nums text-forecast">P{result.whatif_expected_position.toFixed(1)}</dd>
              <dd className="text-sm text-muted">P{result.baseline_expected_position.toFixed(1)} without the scripted stop</dd>
            </div>
            <div>
              <dt className="text-sm text-muted">Gap to leader at the flag</dt>
              <dd className={`font-display text-4xl tabular-nums ${result.time_delta_s < 0 ? "text-good" : "text-danger"}`}>
                {result.time_delta_s > 0 ? "+" : ""}
                {result.time_delta_s.toFixed(1)} s
              </dd>
              <dd className="text-sm text-muted">change from the plan</dd>
            </div>
            <div>
              <dt className="text-sm text-muted">Chance of winning</dt>
              <dd className="font-display text-4xl tabular-nums">{percent(result.whatif_win_prob)}</dd>
              <dd className="text-sm text-muted">{percent(result.baseline_win_prob)} without</dd>
            </div>
          </dl>

          <section>
            <h2 className="font-display text-lg font-semibold">Gap to the leader, lap by lap</h2>
            <LineChart
              title="Average gap to the leader with and without the scripted stop"
              lastX={result.gap_trajectory.length}
              domain={[0, Math.max(1, ...gaps)]}
              format={(v) => `${v.toFixed(0)} s`}
              series={[
                { label: "without", points: result.gap_trajectory.map((g, i) => ({ x: i + 1, y: g.baseline })), className: "stroke-muted" },
                { label: "with", points: result.gap_trajectory.map((g, i) => ({ x: i + 1, y: g.whatif })), className: "stroke-forecast", dashed: true },
              ]}
            />
            <p className="text-sm text-muted">Dashed: with the stop. Laps count from lap {lap}.</p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold">Where {driverName(row)} finishes</h2>
            <table className="w-full max-w-md font-display tabular-nums">
              <thead className="text-left text-sm text-muted">
                <tr className="border-b border-line">
                  <th className="font-normal">Position</th>
                  <th className="text-right font-normal">Without</th>
                  <th className="text-right font-normal">With the stop</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((p) => (
                  <tr key={p} className="border-b border-line/60">
                    <td>P{p}</td>
                    <td className="text-right text-muted">{percent(result.baseline_position_dist[p] ?? 0)}</td>
                    <td className="text-right">{percent(result.re_entry_position_dist[p] ?? 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-3 text-sm text-muted">
              {result.n_simulations} simulated races, without overtaking. Tyre cliff risk {percent(result.cliff_risk)} is a rule of thumb, not a model output.
            </p>
          </section>
        </div>
      ) : (
        <p className="self-center text-muted">Choose a stop on the left to see how it changes the finish.</p>
      )}
    </div>
  );
}
