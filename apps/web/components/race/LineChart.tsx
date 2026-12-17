export type Point = { x: number; y: number | null | undefined };
export type Series = { label: string; points: Point[]; className: string; dashed?: boolean };
export type Band = { x: number; low: number; high: number }[];

const WIDTH = 800;
const HEIGHT = 190;
const LEFT = 56;
const BOTTOM = 20;

/** Lines over laps. Values outside the y domain are clipped, so one pit lap cannot flatten the rest. */
export function LineChart({
  title,
  series,
  band,
  domain,
  lastX,
  format,
}: {
  title: string;
  series: Series[];
  band?: Band;
  domain: [number, number];
  lastX: number;
  format: (y: number) => string;
}) {
  const [low, high] = domain;
  const x = (v: number) => LEFT + ((v - 1) / Math.max(1, lastX - 1)) * (WIDTH - LEFT - 8);
  const y = (v: number) => 8 + ((high - v) / (high - low || 1)) * (HEIGHT - BOTTOM - 8);
  const path = (points: Point[]) =>
    points.reduce((d, p, i) => (p.y == null ? d : `${d}${i === 0 || points[i - 1].y == null ? "M" : "L"}${x(p.x)} ${y(p.y)}`), "");

  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="w-full" role="img" aria-label={title}>
      <clipPath id="plot">
        <rect x={LEFT} y="0" width={WIDTH - LEFT} height={HEIGHT - BOTTOM} />
      </clipPath>
      {[high, (high + low) / 2, low].map((v) => (
        <g key={v}>
          <line x1={LEFT} x2={WIDTH} y1={y(v)} y2={y(v)} className="stroke-line" />
          <text x="0" y={y(v) + 4} className="fill-muted text-xs">
            {format(v)}
          </text>
        </g>
      ))}
      <text x={LEFT} y={HEIGHT - 4} className="fill-muted text-xs">
        Lap 1
      </text>
      <text x={WIDTH} y={HEIGHT - 4} textAnchor="end" className="fill-muted text-xs">
        Lap {lastX}
      </text>
      <g clipPath="url(#plot)">
        {band && band.length > 1 && (
          <path className="fill-forecast/15" d={`M${band.map((b) => `${x(b.x)} ${y(b.high)}`).join("L")}L${[...band].reverse().map((b) => `${x(b.x)} ${y(b.low)}`).join("L")}Z`} />
        )}
        {series.map((s) => (
          <path key={s.label} d={path(s.points)} fill="none" strokeWidth="2" strokeDasharray={s.dashed ? "6 4" : undefined} className={s.className} />
        ))}
      </g>
    </svg>
  );
}
