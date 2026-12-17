import results from "@/lib/results.json";

export const metadata = { title: "Accuracy | PitWall ML" };

const seconds = (s: number) => `${s.toFixed(3)} s`;

export default function AccuracyPage() {
  const gain = (1 - results.hybrid_mae_s / results.persistence_mae_s) * 100;
  return (
    <div className="max-w-3xl space-y-10">
      <section>
        <h1 className="font-display text-3xl font-semibold">
          {gain.toFixed(1)}% better than repeating the last lap
        </h1>
        <p className="mt-3 text-muted">
          Average miss on the next lap over {results.n_test_laps.toLocaleString("en")} laps from races the model never saw: {seconds(results.hybrid_mae_s)}, against {seconds(results.persistence_mae_s)}. On a typical lap the two tie; the gain comes from the unusual ones. The 80% range held {(results.coverage_80_calibrated * 100).toFixed(1)}% of the time with the calibrated quantile model and {(results.hybrid_coverage_80_raw * 100).toFixed(1)}% with the model used here.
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
