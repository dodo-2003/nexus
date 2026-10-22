/**
 * HealthReportView.tsx: renders an M3 dataset health report (removed counts, PII, label
 * balance, lengths, warnings) so a reader can judge whether the data is worth training on.
 * Connects: used by the Datasets page.
 */
import { Badge } from "@/components/ui/badge";
import { KeyValueTable } from "@/components/shared/KeyValueTable";

interface HealthReportViewProps {
  report: Record<string, unknown>;
}

/** Pretty health report. Fields are optional because reports may come from older runs. */
export function HealthReportView({ report }: HealthReportViewProps) {
  const removed = (report.removed ?? {}) as Record<string, number>;
  const pii = (report.pii ?? {}) as Record<string, number>;
  const labels = (report.label_counts ?? {}) as Record<string, number>;
  const split = (report.split ?? {}) as Record<string, number>;
  const warnings = (report.warnings ?? []) as string[];
  const length = (report.length ?? {}) as Record<string, Record<string, number>>;
  return (
    <div className="space-y-3">
      <KeyValueTable
        rows={[
          {
            label: "Generated / kept",
            value: `${String(report.generated)} / ${String(report.kept)}`,
          },
          {
            label: "Removed",
            value:
              Object.entries(removed)
                .filter(([, v]) => v > 0)
                .map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`)
                .join(", ") || "nothing",
          },
          {
            label: "PII scrubbed",
            value: `${pii.entities_scrubbed ?? 0} entities in ${pii.examples_affected ?? 0} examples`,
          },
          { label: "Held-out excluded", value: String(report.held_out_excluded ?? 0) },
          {
            label: "Split",
            value: `${split.train ?? 0} train · ${split.valid ?? 0} valid · ${split.held_out ?? 0} held out`,
          },
          {
            label: "Input length (chars)",
            value: length.input_chars
              ? `min ${length.input_chars.min}, median ${length.input_chars.median}, max ${length.input_chars.max}`
              : "–",
          },
          {
            label: "Teacher / backend",
            value: `${String(report.teacher)} / ${String(report.backend)}`,
          },
        ]}
      />
      {Object.keys(labels).length > 0 ? (
        <div className="flex flex-wrap gap-1">
          {Object.entries(labels).map(([k, v]) => (
            <Badge key={k} variant="secondary">
              {k}: {v}
            </Badge>
          ))}
          {report.label_balance_ratio ? (
            <Badge variant="outline">balance ratio {String(report.label_balance_ratio)}</Badge>
          ) : null}
        </div>
      ) : null}
      {warnings.length > 0 ? (
        <ul className="list-disc pl-5 text-sm text-amber-700 dark:text-amber-300">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
