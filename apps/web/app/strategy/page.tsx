"use client";

import { useEffect, useState } from "react";
import { LineChart } from "@/components/race/LineChart";
import { Portrait } from "@/components/race/Portrait";
import { DEMO, getDecisionLaps, getSessions, getTower, simulateStop } from "@/lib/data";
import { defaultRace, driverName, type Session, type Tower, type WhatIf } from "@/lib/race";

/** Stops compared: straight away, or after this many more laps. */
const STOP_AFTER = [0, 4, 8];
const COMPOUNDS = ["SOFT", "MEDIUM", "HARD"];
const START_LAP = 20;
/** Stops closer in race time than this are not worth calling apart. */
const SAME_TIME_S = 1;
const SETTLE_MS = 500;

const select = "rounded border border-line bg-surface px-3 py-2 font-display text-lg text-ink";

/** ``after`` null means no further stop. */
type Option = { after: number | null; answer: WhatIf };

export default function StrategyPage() {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [replayId, setReplayId] = useState("");
  const [decisionLaps, setDecisionLaps] = useState<number[] | null>(null);
  const [driver, setDriver] = useState<number | null>(null);
  const [lap, setLap] = useState(START_LAP);
  const [compound, setCompound] = useState("HARD");
  const [push, setPush] = useState(0);
  const [tower, setTower] = useState<Tower | null>(null);
  const [options, setOptions] = useState<Option[]>([]);
  const [done, setDone] = useState(false);
  const [chosen, setChosen] = useState<number | null | undefined>(undefined);

  // Read the deep link from the race page once, without useSearchParams (static export).
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    Promise.all([getSessions(), getDecisionLaps()]).then(([list, laps]) => {
      const wanted = Number(query.get("lap")) || START_LAP;
      setDecisionLaps(laps);
      setLap(laps ? (laps.findLast((n) => n <= wanted) ?? laps[0]) : wanted);
      setDriver(Number(query.get("driver")) || null);
      setSessions(list);
      setReplayId(list.find((s) => s.id === query.get("replay"))?.id ?? defaultRace(list)?.id ?? "");
    });
  }, []);

  useEffect(() => {
    if (!replayId) return;
    let stale = false;
    getTower(replayId, lap).then((data) => {
      if (!stale) setTower(data);
    });
    return () => {
      stale = true;
    };
  }, [replayId, lap]);

  const rows = tower?.lap === lap ? tower.rows.filter((r) => r.running) : [];
  const row = rows.find((r) => r.driver_number === driver) ?? rows[0];
  const number = row?.driver_number;
  const totalLaps = tower?.total_laps ?? 0;
  // Running to the flag is only legal once a car has already changed tyres.
  const canStayOut = (row?.stint_no ?? 1) > 1;

  useEffect(() => {
    setOptions([]);
    setChosen(undefined);
    setDone(false);
    if (number == null || !totalLaps) return;
    let stale = false;
    const timer = setTimeout(async () => {
      const found: Option[] = [];
      const stops: (number | null)[] = STOP_AFTER.filter((a) => lap + a < totalLaps);
      for (const after of canStayOut ? [...stops, null] : stops) {
        const answer = await simulateStop({ replayId, driver: number, lap, totalLaps, after, compound, push });
        if (stale) return;
        if (answer) found.push({ after, answer });
        setOptions([...found]);
      }
      setDone(true);
    }, SETTLE_MS);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [replayId, number, lap, totalLaps, canStayOut, compound, push]);

  const ranked = [...options].sort((a, b) => a.answer.time_delta_s - b.answer.time_delta_s);
  const best = ranked[0];
  const saved = best ? ranked[ranked.length - 1].answer.time_delta_s - best.answer.time_delta_s : 0;
  const close = ranked.length > 1 && saved < SAME_TIME_S;
  const shown = options.find((o) => o.after === chosen) ?? best;
  const name = row ? driverName(row) : "this driver";
  const stopLap = (after: number) => lap + after + 1;
  const when = (after: number | null) => (after === null ? "No more stops" : after === 0 ? "Next lap" : `In ${after} laps`);
  const gaps = shown ? shown.answer.gap_trajectory.flatMap((g) => [g.baseline, g.whatif]) : [];

  return (
    <div className="max-w-3xl space-y-8">
      <div className="flex items-center gap-4">
        <Portrait code={row?.code ?? null} team={row?.team ?? null} size={72} />
        <h1 className="font-display text-3xl font-semibold">When should {name} pit?</h1>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <select aria-label="Race" className={select} value={replayId} onChange={(e) => setReplayId(e.target.value)}>
          {sessions.map((s) => (
            <option key={s.id} value={s.id}>
              {s.label}
            </option>
          ))}
        </select>
        <select aria-label="Driver" className={select} value={number ?? ""} onChange={(e) => setDriver(Number(e.target.value))}>
          {rows.map((r) => (
            <option key={r.driver_number} value={r.driver_number}>
              {driverName(r)}, running P{r.position}
            </option>
          ))}
        </select>
        {decisionLaps ? (
          <select aria-label="Lap" className={select} value={lap} onChange={(e) => setLap(Number(e.target.value))}>
            {decisionLaps.map((n) => (
              <option key={n} value={n}>
                after lap {n}
              </option>
            ))}
          </select>
        ) : (
          <label className="flex min-w-56 flex-1 items-center gap-3 font-display text-lg">
            <span className="w-28">after lap {lap}</span>
            <input type="range" min={2} max={Math.max(2, totalLaps - 2)} value={lap} onChange={(e) => setLap(Number(e.target.value))} className="flex-1" />
          </label>
        )}
      </div>

      <div aria-live="polite">
        {!done ? (
          <p className="text-lg text-muted">Running the race a few hundred times for each option. {options.length} of {STOP_AFTER.length} done, a few seconds each.</p>
        ) : !best ? (
          <p className="text-lg text-danger">No answer for this lap. Try another lap, or check that the API has a model loaded.</p>
        ) : (
          <p className="font-display text-2xl">
            {close ? (
              <>It makes little difference: the options are within {Math.max(0.1, saved).toFixed(1)} s of each other.</>
            ) : (
              <>
                <b className="text-forecast">{best.after === null ? "Stay out to the flag." : `Pit on lap ${stopLap(best.after)}.`}</b>{" "}
                {ranked.length > 1 && `${saved.toFixed(1)} s faster than the worst option here, `}finishing about P{best.answer.whatif_expected_position.toFixed(1)}.
              </>
            )}
          </p>
        )}
      </div>

      {options.length > 0 && (
        <table className="w-full font-display text-lg tabular-nums">
          <caption className="sr-only">Pit stop options compared. Choose one to see its detail.</caption>
          <thead className="text-left text-sm text-muted">
            <tr className="border-b border-line">
              <th className="py-1 font-normal">Stop</th>
              <th className="text-right font-normal">Expected finish</th>
              <th className="text-right font-normal">Race time vs usual plan</th>
            </tr>
          </thead>
          <tbody>
            {options.map(({ after, answer }) => (
              <tr key={after ?? "none"} onClick={() => setChosen(after)} className={`cursor-pointer border-b border-line/60 ${shown?.after === after ? "bg-raised" : "hover:bg-raised/60"}`}>
                <td className="py-2 pl-1">
                  <button type="button" aria-pressed={shown?.after === after}>
                    {when(after)} {after !== null && <span className="text-muted">(lap {stopLap(after)})</span>}
                  </button>
                </td>
                <td className="text-right">P{answer.whatif_expected_position.toFixed(1)}</td>
                <td className="pr-1 text-right">
                  {answer.time_delta_s > 0 ? "+" : ""}
                  {answer.time_delta_s.toFixed(1)} s
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {shown && (
        <section>
          <h2 className="font-display text-lg font-semibold">{shown.after === null ? "Staying out" : `Stopping on lap ${stopLap(shown.after)}`}: gap to the leader</h2>
          <LineChart
            title="Average gap to the leader with this plan and with the usual one-stop plan"
            lastX={shown.answer.gap_trajectory.length}
            domain={[0, Math.max(1, ...gaps)]}
            format={(v) => `${v.toFixed(0)} s`}
            series={[
              { label: "usual plan", points: shown.answer.gap_trajectory.map((g, i) => ({ x: i + 1, y: g.baseline })), className: "stroke-muted" },
              { label: "this plan", points: shown.answer.gap_trajectory.map((g, i) => ({ x: i + 1, y: g.whatif })), className: "stroke-forecast", dashed: true },
            ]}
          />
          <p className="text-sm text-muted">
            Blue dashed is this plan; grey is the usual one-stop plan, which the table&rsquo;s time column compares against. Tyre wear is measured from past races. Laps count from lap {lap}. Overtaking is not modelled and everyone holds their current pace, so finishing positions look more certain than a real race.
          </p>
        </section>
      )}

      {!DEMO && (
        <details className="text-sm text-muted">
          <summary className="cursor-pointer">More options</summary>
          <div className="mt-3 flex flex-wrap items-end gap-6">
            <label>
              New tyre
              <select className={`${select} mt-1 block`} value={compound} onChange={(e) => setCompound(e.target.value)}>
                {COMPOUNDS.map((c) => (
                  <option key={c} value={c}>
                    {c.toLowerCase()}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Pace change per lap: {push > 0 ? "+" : ""}
              {push.toFixed(2)} s (minus is pushing harder)
              <input type="range" min={-0.5} max={0.5} step={0.05} value={push} onChange={(e) => setPush(Number(e.target.value))} className="block w-64" />
            </label>
          </div>
        </details>
      )}
    </div>
  );
}
