import { isRecord } from "@/lib/fetcher";

type DriftMetric = {
  feature: string;
  ks_statistic: number;
  ks_pvalue: number | null;
  wasserstein: number;
  psi: number;
  js_divergence: number;
  drifted: boolean;
  severity: string;
  reference_mean: number;
  current_mean: number;
  relative_shift_pct: number;
};

export type EraReport = {
  status: "available" | "no_data" | "unavailable";
  reason: string | null;
  reference_era: string;
  current_era: string;
  n_reference_sessions: number;
  n_current_sessions: number;
  results: DriftMetric[];
  metric_count: number;
  overall_drift_ratio: number;
  max_severity: string;
  broken_features: string[];
  source_fingerprint: string;
};

export function parseEraReport(value: unknown): EraReport | null {
  if (!isRecord(value) || (value.status !== "available" && value.status !== "no_data" && value.status !== "unavailable")) return null;
  if (!Array.isArray(value.results)) return null;
  const results = value.results.filter((row): row is DriftMetric =>
    isRecord(row) && typeof row.feature === "string" &&
    typeof row.ks_statistic === "number" && typeof row.wasserstein === "number" &&
    typeof row.psi === "number" && typeof row.js_divergence === "number" &&
    typeof row.drifted === "boolean" && typeof row.severity === "string" &&
    typeof row.reference_mean === "number" && typeof row.current_mean === "number" &&
    typeof row.reference_std === "number" && typeof row.current_std === "number" &&
    typeof row.relative_shift_pct === "number" &&
    (row.ks_pvalue === null || typeof row.ks_pvalue === "number"),
  );
  if (
    results.length !== value.results.length || typeof value.reference_era !== "string" ||
    typeof value.current_era !== "string" || typeof value.n_reference_sessions !== "number" ||
    typeof value.n_current_sessions !== "number" || typeof value.metric_count !== "number" ||
    typeof value.overall_drift_ratio !== "number" || typeof value.max_severity !== "string" ||
    typeof value.source_fingerprint !== "string"
  ) return null;
  return {
    status: value.status,
    reason: typeof value.reason === "string" ? value.reason : null,
    reference_era: value.reference_era,
    current_era: value.current_era,
    n_reference_sessions: value.n_reference_sessions,
    n_current_sessions: value.n_current_sessions,
    results,
    metric_count: value.metric_count,
    overall_drift_ratio: value.overall_drift_ratio,
    max_severity: value.max_severity,
    broken_features: Array.isArray(value.broken_features) ? value.broken_features.filter((item): item is string => typeof item === "string") : [],
    source_fingerprint: value.source_fingerprint,
  };
}
