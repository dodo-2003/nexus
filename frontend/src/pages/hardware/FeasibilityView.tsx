/**
 * FeasibilityView.tsx: renders one M1 feasibility verdict (fit badge, memory breakdown,
 * predicted minutes, the preset, and the predictor's reasons).
 * Serves: M1. Connects: used by HardwarePage (recommendation card) and FitChecker (result).
 */
import { FitBadge } from "@/components/shared/FitBadge";
import { KeyValueTable } from "@/components/shared/KeyValueTable";

import type { Feasibility } from "@/api/hooks/useHardware";

interface FeasibilityViewProps {
  feasibility: Feasibility;
}

/** Verdict, predicted memory with its breakdown, minutes, and the preset. */
export function FeasibilityView({ feasibility: f }: FeasibilityViewProps) {
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <span className="text-lg font-semibold">{f.model_id}</span>
        <FitBadge fits={f.fits} />
      </div>
      <KeyValueTable
        rows={[
          {
            label: "Predicted peak",
            value: `${f.predicted_peak_gb} GB (budget ${f.budget_gb} GB)`,
          },
          {
            label: "Breakdown",
            value: Object.entries(f.breakdown_gb)
              .map(([k, v]) => `${k} ${v} GB`)
              .join(" + "),
          },
          { label: "Resident when serving", value: `${f.resident_gb} GB` },
          { label: "Predicted training time", value: `${f.predicted_minutes} min` },
          {
            label: "Preset",
            value: `rank ${f.config.rank}, α ${f.config.alpha}, seq ${f.config.seq_len}, batch ${f.config.batch_size}, ${f.config.iters} iters, ${f.config.num_layers} layers, lr ${f.config.learning_rate}, ${f.config.precision}`,
          },
        ]}
      />
      {f.reasons.length > 0 ? (
        <ul className="list-disc pl-5 text-sm text-muted-foreground">
          {f.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
