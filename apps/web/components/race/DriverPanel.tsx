import Link from "next/link";
import { Portrait } from "@/components/race/Portrait";
import { driverName, lapTime, type TowerRow } from "@/lib/race";

export function DriverPanel({ row, replayId, lap }: { row: TowerRow; replayId: string; lap: number }) {
  const forecast = row.forecast;
  return (
    <aside aria-label="Selected driver" className="border-line md:border-l md:pl-6">
      <div className="flex items-center gap-3">
        <Portrait code={row.code} team={row.team} size={64} />
        <div>
          <h2 className="font-display text-2xl font-semibold">{driverName(row)}</h2>
          <p className="text-sm text-muted">{row.team}</p>
        </div>
      </div>
      {forecast ? (
        <dl className="mt-5 space-y-5">
          <div>
            <dt className="text-sm text-muted">Lap {lap + 1} forecast</dt>
            <dd className="font-display text-3xl tabular-nums text-forecast">{lapTime(forecast.q50)}</dd>
            <dd className="text-sm text-muted">
              8 times in 10 between {lapTime(forecast.q10)} and {lapTime(forecast.q90)}
            </dd>
          </div>
          {forecast.pit_next_3 != null && (
            <div>
              <dt className="text-sm text-muted">Chance of pitting within 3 laps</dt>
              <dd className="font-display text-3xl tabular-nums">{Math.round(forecast.pit_next_3 * 100)}%</dd>
            </div>
          )}
        </dl>
      ) : (
        <p className="mt-5 text-sm text-muted">No forecast: this car did not finish lap {lap}.</p>
      )}
      <Link href={`/strategy?replay=${encodeURIComponent(replayId)}&driver=${row.driver_number}&lap=${lap}`} className="mt-6 inline-block rounded border border-line px-3 py-2 text-sm hover:bg-raised">
        Try a pit stop
      </Link>
    </aside>
  );
}
