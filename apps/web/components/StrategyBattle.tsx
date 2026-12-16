import Link from "next/link";

export type BattleDriver = {
  code: string;
  driverNumber: number;
  color: string;
  team?: string;
  tyre?: "S" | "M" | "H" | "I" | "W";
  tyreAge?: number;
};

function Car({ driver }: { driver: BattleDriver }) {
  return (
    <div className="flex items-center gap-3">
      <span className="w-10 h-10 rounded-xl flex items-center justify-center font-black text-white border border-white/10" style={{ background: driver.color }}>
        {driver.code.slice(0, 3)}
      </span>
      <div>
        <div className="font-black text-sm">
          {driver.code} <span className="font-normal text-pitwall-fog">#{driver.driverNumber}</span>
        </div>
        <div className="text-[11px] text-pitwall-muted">
          {driver.team} • {driver.tyre ?? "?"} • age {driver.tyreAge ?? "?"}
        </div>
      </div>
    </div>
  );
}

/** The closest pair on the road. Pit scenarios are simulated on the strategy page. */
export function StrategyBattle({ driverA, driverB, gap }: { driverA?: BattleDriver; driverB?: BattleDriver; gap?: number }) {
  return (
    <div className="rounded-xl overflow-hidden border border-pitwall-border bg-pitwall-card">
      <div className="px-4 py-3 border-b border-pitwall-border bg-pitwall-bg">
        <h3 className="font-black tracking-tight text-sm">CLOSEST BATTLE</h3>
      </div>
      {driverA && driverB && gap !== undefined ? (
        <div className="p-4 space-y-3">
          <Car driver={driverA} />
          <div className="font-mono text-xl font-black">
            +{gap.toFixed(2)}s <span className="text-xs font-normal text-pitwall-muted">behind</span>
          </div>
          <Car driver={driverB} />
          <Link href={`/strategy?driver=${driverA.driverNumber}`} className="inline-block text-xs text-pitwall-cyan hover:underline">
            Simulate a pit stop for {driverA.code}
          </Link>
        </div>
      ) : (
        <div className="p-6 text-center text-xs text-pitwall-muted">No timing data for a battle yet.</div>
      )}
    </div>
  );
}

export default StrategyBattle;
