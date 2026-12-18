import results from "@/lib/results.json";

export const metadata = { title: "Accuracy | PitWall ML" };

const seconds = (s: number) => `${s.toFixed(3)} s`;

export default function AccuracyPage() {
  const gain = (1 - results.hybrid_mae_s / results.persistence_mae_s) * 100;
  return (
    <div className="max-w-3xl space-y-10">
      <section>
        <h1 className="font-display text-3xl font-semibold">Can you trust the forecast?</h1>
        <p className="mt-3 text-lg">
          On a typical lap it misses by {results.hybrid_median_abs_s.toFixed(1)} s. It is {gain.toFixed(1)}% better than guessing &ldquo;same as the last lap&rdquo;, so trust it a little more than that, and no further.
        </p>
        <p className="mt-3 text-muted">
          Tested on {results.n_test_laps.toLocaleString("en")} laps from races it never saw. Average miss {seconds(results.hybrid_mae_s)}, against {seconds(results.persistence_mae_s)} for the same-as-last-lap guess. Its &ldquo;8 times in 10&rdquo; range held {(results.hybrid_coverage_80_raw * 100).toFixed(0)}% of the time, so it is slightly too narrow.
        </p>
      </section>

      <section>
        <h2 className="font-display text-xl font-semibold">Held-out races</h2>
        <table className="mt-2 w-full font-display text-lg tabular-nums">
          <thead className="text-left text-sm text-muted">
            <tr className="border-b border-line">
              <th className="font-normal">Race</th>
              <th className="text-right font-normal">Laps</th>
              <th className="text-right font-normal">Repeat last lap</th>
              <th className="text-right font-normal">Model</th>
            </tr>
          </thead>
          <tbody>
            {results.races.map((r) => (
              <tr key={r.name} className="border-b border-line/60">
                <td className="py-1.5">{r.name}</td>
                <td className="text-right">{r.n}</td>
                <td className="text-right text-muted">{seconds(r.persistence_mae_s)}</td>
                <td className="text-right text-forecast">{seconds(r.hybrid_mae_s)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2 className="font-display text-xl font-semibold">How much a worn tyre costs</h2>
        <p className="mt-2 text-muted">
          Seconds lost for each lap of age:{" "}
          {Object.entries(results.tyre_wear).map(([name, s]) => `${name.toLowerCase()} ${s.toFixed(3)}`).join(", ")}. Looking {results.wear_check.horizon_laps} laps ahead on the held-out races, the forecast misses by{" "}
          {seconds(results.wear_check.mae_with_wear_s)} with this, against {seconds(results.wear_check.mae_lap_trend_only_s)} without it.
        </p>
      </section>

      <section>
        <h2 className="font-display text-xl font-semibold">What these numbers do not show</h2>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-muted">
          <li>Three races from one season; another set could rank the models differently.</li>
          <li>The gain is real but small.</li>
          <li>The 80% range falls short on circuits the model has not seen.</li>
          <li>The 2026 season is not evaluated.</li>
        </ul>
      </section>
    </div>
  );
}
