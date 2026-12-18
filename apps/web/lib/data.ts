import { API_URL, fetchJson } from "@/lib/api";
import type { Session, Tower, Trace, WhatIf } from "@/lib/race";

/** The hosted site has no backend, so it reads one saved race (scripts/export_demo.py). */
export const DEMO = process.env.NEXT_PUBLIC_DEMO === "true";

export const SIMULATIONS = 200;
/** A simulation takes seconds; the API itself gives up after 60. */
const SIMULATION_TIMEOUT_MS = 65_000;
const BUSY_RETRY_MS = 2000;
const BUSY_RETRIES = 45;

type DemoIndex = { session: Session; decision_laps: number[] };

const demo = <T>(name: string) => fetchJson<T>(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/demo/${name}.json`);
const api = <T>(path: string) => fetchJson<T>(`${API_URL}${path}`);
const race = (replayId: string) => `replay_id=${encodeURIComponent(replayId)}`;

export async function getSessions(): Promise<Session[]> {
  if (DEMO) {
    const index = await demo<DemoIndex>("index");
    return index ? [index.session] : [];
  }
  return ((await api<Session[]>("/race/sessions")) ?? []).filter((s) => s.available);
}

/** Laps a stop can be simulated from; null means any lap. */
export async function getDecisionLaps(): Promise<number[] | null> {
  return DEMO ? ((await demo<DemoIndex>("index"))?.decision_laps ?? []) : null;
}

export const getTower = (replayId: string, lap: number) => (DEMO ? demo<Tower>(`tower-${lap}`) : api<Tower>(`/race/tower?${race(replayId)}&lap=${lap}`));

export const getTrace = (replayId: string, driver: number) => (DEMO ? demo<Trace>(`trace-${driver}`) : api<Trace>(`/race/trace?${race(replayId)}&driver=${driver}`));

export type Stop = {
  replayId: string;
  driver: number;
  lap: number;
  totalLaps: number;
  /** Full laps run before the car comes in. */
  /** null: no further stop. */
  after: number | null;
  compound: string;
  push: number;
};

export async function simulateStop(stop: Stop): Promise<WhatIf | null> {
  if (DEMO) return (await demo<Record<string, WhatIf>>(`whatif-${stop.lap}`))?.[`${stop.driver}-${stop.after ?? "none"}`] ?? null;
  const body = {
    replay_id: stop.replayId,
    driver_number: stop.driver,
    current_lap: stop.lap,
    // A lap past the flag means no stop.
    target_pit_lap: stop.after === null ? stop.totalLaps + 1 : stop.lap + stop.after,
    target_compound: stop.compound,
    push_pace_delta_s: stop.push,
    remaining_laps: stop.totalLaps - stop.lap,
    simulations: SIMULATIONS,
  };
  // The API runs one simulation at a time and answers 429 while it is busy.
  for (let attempt = 0; attempt < BUSY_RETRIES; attempt++) {
    const response = await fetch(`${API_URL}/whatif`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(SIMULATION_TIMEOUT_MS),
    }).catch(() => null);
    if (response?.ok) return (await response.json()) as WhatIf;
    if (response?.status !== 429) return null;
    await new Promise((resolve) => setTimeout(resolve, BUSY_RETRY_MS));
  }
  return null;
}
