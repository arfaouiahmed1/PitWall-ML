import { Compound } from "@/components/race/Compound";
import { Portrait } from "@/components/race/Portrait";
import { driverName, lapTime, spread, type TowerRow } from "@/lib/race";

function gap(row: TowerRow): string {
  if (!row.running) return "out";
  if (row.gap_to_leader_s == null) return "—";
  return row.gap_to_leader_s === 0 ? "leader" : `+${row.gap_to_leader_s.toFixed(1)}`;
}

export function TimingTower({ rows, selected, onSelect }: { rows: TowerRow[]; selected: number | null; onSelect: (driver: number) => void }) {
  return (
    <table className="w-full font-display text-base tabular-nums">
      <caption className="sr-only">Running order with tyre and next-lap forecast. Choose a driver for detail.</caption>
      <thead className="text-left text-sm text-muted">
        <tr className="border-b border-line">
          <th className="w-8 py-2 font-normal">Pos</th>
          <th className="font-normal">Driver</th>
          <th className="text-right font-normal">Gap</th>
          <th className="pl-4 font-normal">Tyre</th>
          <th className="hidden text-right font-normal sm:table-cell">Last lap</th>
          <th className="text-right font-normal">Next lap</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr
            key={row.driver_number}
            onClick={() => onSelect(row.driver_number)}
            className={`cursor-pointer border-b border-line/60 ${selected === row.driver_number ? "bg-raised" : "hover:bg-raised/60"} ${row.running ? "" : "text-muted"}`}
          >
            <td className="py-1.5 pl-1 text-muted">{row.position ?? "—"}</td>
            <td>
              <button type="button" aria-pressed={selected === row.driver_number} className="inline-flex items-center gap-2 align-middle font-semibold">
                <Portrait code={row.code} team={row.team} size={28} />
                {driverName(row)}
              </button>
              <span className="ml-2 hidden text-sm text-muted lg:inline">{row.team}</span>
            </td>
            <td className="text-right">{gap(row)}</td>
            <td className="pl-4">
              <Compound name={row.compound} age={row.tyre_age} />
            </td>
            <td className="hidden text-right sm:table-cell">{lapTime(row.last_lap_s)}</td>
            <td className="pr-1 text-right text-forecast">
              {row.forecast ? (
                <>
                  {lapTime(row.forecast.q50)} <span className="text-sm text-muted">{spread(row.forecast)}</span>
                </>
              ) : (
                "—"
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
