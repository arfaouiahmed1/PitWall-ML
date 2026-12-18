export type Quantiles = { q10: number; q50: number; q90: number };

export type TowerRow = {
  driver_number: number;
  code: string | null;
  team: string | null;
  position: number | null;
  running: boolean;
  gap_to_leader_s: number | null;
  last_lap_s: number | null;
  compound: string;
  tyre_age: number | null;
  stint_no: number | null;
  forecast: (Quantiles & { pit_next_3: number | null }) | null;
};

export type Tower = {
  lap: number;
  total_laps: number | null;
  track_status: string;
  rows: TowerRow[];
};

export type Trace = {
  total_laps: number | null;
  held_out: boolean;
  laps: ({ lap: number; actual: number | null } & Partial<Quantiles>)[];
  mean_miss_s: number | null;
  repeat_last_miss_s: number | null;
};

export type WhatIf = {
  time_delta_s: number;
  whatif_expected_position: number;
  gap_trajectory: { lap: number; baseline: number; whatif: number }[];
};

export type Session = { id: string; season: number | null; session_type: string; label: string; available: boolean };

export const driverName = (row: { code: string | null; driver_number: number }) => row.code ?? `#${row.driver_number}`;

/** 89.545 -> "1:29.55". */
export function lapTime(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${(seconds - minutes * 60).toFixed(2).padStart(5, "0")}`;
}

/** Half the width of the 80% range, as "±0.28". */
export const spread = (q: Quantiles) => `±${((q.q90 - q.q10) / 2).toFixed(2)}`;

/** The newest full race; testing days and practice have little to show. */
export function defaultRace(sessions: Session[]): Session | undefined {
  const races = sessions.filter((s) => s.session_type === "R");
  return [...races].sort((a, b) => (b.season ?? 0) - (a.season ?? 0))[0] ?? sessions[0];
}
