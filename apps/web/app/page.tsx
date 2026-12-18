"use client";

import { useEffect, useState } from "react";
import { DriverPanel } from "@/components/race/DriverPanel";
import { LapTrace } from "@/components/race/LapTrace";
import { TimingTower } from "@/components/race/TimingTower";
import { DEMO, getSessions, getTower } from "@/lib/data";
import { defaultRace, driverName, type Session, type Tower } from "@/lib/race";

const START_LAP = 20;
const PLAY_INTERVAL_MS = 1500;

export default function RacePage() {
  const [sessions, setSessions] = useState<Session[] | null>(null);
  const [replayId, setReplayId] = useState("");
  const [lap, setLap] = useState(START_LAP);
  const [playing, setPlaying] = useState(false);
  const [tower, setTower] = useState<Tower | null>(null);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);

  useEffect(() => {
    getSessions().then((timed) => {
      setSessions(timed);
      setReplayId(defaultRace(timed)?.id ?? "");
    });
  }, []);

  useEffect(() => {
    if (!replayId) return;
    let stale = false;
    getTower(replayId, lap).then((data) => {
      if (stale) return;
      setTower(data);
      setFailed(!data);
    });
    return () => {
      stale = true;
    };
  }, [replayId, lap]);

  const lastLap = tower?.total_laps ?? lap;
  const running = playing && lap < lastLap;

  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => setLap((n) => n + 1), PLAY_INTERVAL_MS);
    return () => clearTimeout(timer);
  }, [running, lap]);

  if (sessions?.length === 0) {
    return <p className="text-muted">No recorded races to show. Start the API, then reload.</p>;
  }
  const empty = tower?.rows.every((r) => r.last_lap_s == null) ?? false;
  const row = tower?.rows.find((r) => r.driver_number === selected) ?? tower?.rows[0];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="w-full">
          <h1 className="font-display text-3xl font-semibold">How fast will each driver&rsquo;s next lap be?</h1>
          <p className="mt-1 text-muted">
            A recorded race, replayed lap by lap. <span className="text-forecast">Blue is what the model expected.</span> Pick a driver to check it against what happened.
            {DEMO && " This hosted copy holds one race."}
          </p>
        </div>
        <select
          aria-label="Race"
          value={replayId}
          onChange={(e) => {
            setReplayId(e.target.value);
            setSelected(null);
          }}
          className="max-w-full rounded border border-line bg-surface px-3 py-2 font-display text-lg"
        >
          {sessions?.map((s) => (
            <option key={s.id} value={s.id}>
              {s.label}
            </option>
          ))}
        </select>
        <label className="flex min-w-64 flex-1 items-center gap-3 font-display text-lg tabular-nums">
          <span className="w-28">
            Lap {lap} of {tower?.total_laps ?? "—"}
          </span>
          <input type="range" min={1} max={Math.max(lastLap, lap)} value={lap} onChange={(e) => setLap(Number(e.target.value))} className="flex-1 accent-[rgb(var(--forecast))]" />
        </label>
        <button type="button" onClick={() => setPlaying(!running)} className="w-20 rounded border border-line py-2 text-sm hover:bg-raised">
          {running ? "Pause" : "Play"}
        </button>
      </div>

      {tower && tower.track_status !== "GREEN" && <p className="text-caution">Track status: {tower.track_status.toLowerCase()}</p>}
      {(failed || empty) && <p className="text-muted">No timed laps at lap {lap} in this recording. Pick another lap or race.</p>}

      {tower && row && !failed && !empty && <LapTrace replayId={replayId} driver={row.driver_number} name={driverName(row)} lap={tower.lap} />}

      {tower && row && !failed && !empty && (
        <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_16rem]">
          <div className="overflow-x-auto">
            <TimingTower rows={tower.rows} selected={row.driver_number} onSelect={setSelected} />
          </div>
          <DriverPanel row={row} replayId={replayId} lap={tower.lap} />
        </div>
      )}
    </div>
  );
}
