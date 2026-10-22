/**
 * AdaptersPage.tsx: the "Adapters" page. Proposal module: M5 Adapter Registry and Runtime.
 * Lists registered specialists (version, backend, base, size, eval summary, active),
 * with activate / export / benchmark / delete, a zip import, and the runtime panel.
 * Connects: routed from src/routes.tsx; data via src/api/hooks/useAdapters.ts and useRuntime.ts.
 */
import { useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { JobProgress } from "@/components/shared/JobProgress";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatBytes, formatMs } from "@/lib/format";

import {
  adapterExportUrl,
  useActivateAdapter,
  useAdapters,
  useBenchmarkSwap,
  useDeleteAdapter,
  useImportAdapter,
} from "@/api/hooks/useAdapters";
import type { SwapBenchmark } from "@/api/hooks/useAdapters";
import { useEvaluations, useStartEvaluation } from "@/api/hooks/useDashboard";

import { RuntimePanel } from "./RuntimePanel";

/** The Adapters page. */
export function AdaptersPage() {
  const adapters = useAdapters();
  const activate = useActivateAdapter();
  const remove = useDeleteAdapter();
  const benchmark = useBenchmarkSwap();
  const importZip = useImportAdapter();
  const fileInput = useRef<HTMLInputElement>(null);
  const [bench, setBench] = useState<SwapBenchmark | null>(null);
  const evaluate = useStartEvaluation();
  const evaluations = useEvaluations();
  const [evalJob, setEvalJob] = useState<string | null>(null);

  function onDelete(id: string, name: string) {
    if (window.confirm(`Delete adapter ${name}? This removes its files.`)) remove.mutate(id);
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Adapters"
        module="M5"
        description="Registered specialists. One adapter per task is active; export to share, import to use one trained elsewhere."
        actions={
          <>
            <input
              ref={fileInput}
              type="file"
              accept=".zip"
              className="hidden"
              aria-label="Import adapter zip"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) importZip.mutate(file);
                e.target.value = "";
              }}
            />
            <Button variant="outline" onClick={() => fileInput.current?.click()}>
              {importZip.isPending ? "Importing…" : "Import zip"}
            </Button>
          </>
        }
      />
      {importZip.isError ? <p className="text-sm text-destructive">Import failed.</p> : null}
      {importZip.data ? (
        <p className="text-sm text-muted-foreground">
          Imported {importZip.data.adapter.name} v{importZip.data.adapter.version}
          {importZip.data.created_task ? " (a draft task was created for it)" : ""}.
        </p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Registered adapters</CardTitle>
            <CardDescription>
              {adapters.data?.length ?? 0} adapter(s). Train one on the Training page.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {adapters.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
            {adapters.data && adapters.data.length === 0 ? (
              <p className="text-sm text-muted-foreground">No adapters yet.</p>
            ) : null}
            {adapters.data && adapters.data.length > 0 ? (
              <table className="w-full text-sm">
                <thead className="text-left text-muted-foreground">
                  <tr>
                    <th className="py-1">Name</th>
                    <th>Backend / base</th>
                    <th>Size</th>
                    <th>Eval</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {adapters.data.map((a) => (
                    <tr key={a.id} className="border-t align-top">
                      <td className="py-2">
                        <div className="font-medium">
                          {a.name} <span className="text-muted-foreground">v{a.version}</span>{" "}
                          {a.is_active ? <Badge>active</Badge> : null}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {new Date(a.created_at).toLocaleString()}
                        </div>
                      </td>
                      <td>
                        <Badge variant="secondary">{a.backend}</Badge>{" "}
                        <span className="text-xs">{a.base_model}</span>
                      </td>
                      <td>{formatBytes(a.size_bytes)}</td>
                      <td className="text-xs">
                        {Object.keys(a.eval_summary).length === 0
                          ? "not evaluated"
                          : Object.entries(a.eval_summary)
                              .slice(0, 3)
                              .map(([k, v]) => `${k}: ${String(v)}`)
                              .join(", ")}
                      </td>
                      <td className="space-x-1 whitespace-nowrap">
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={a.is_active || activate.isPending}
                          onClick={() => activate.mutate(a.id)}
                        >
                          Activate
                        </Button>
                        <Button size="xs" variant="outline" asChild>
                          <a href={adapterExportUrl(a.id)} download>
                            Export
                          </a>
                        </Button>
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={benchmark.isPending}
                          onClick={() => benchmark.mutate(a.id, { onSuccess: setBench })}
                        >
                          Benchmark swap
                        </Button>
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={evaluate.isPending}
                          onClick={() =>
                            evaluate.mutate(
                              { task_id: a.task_id, adapter_id: a.id },
                              { onSuccess: (job) => setEvalJob(job.id) },
                            )
                          }
                        >
                          Evaluate
                        </Button>
                        <Button
                          size="xs"
                          variant="destructive"
                          onClick={() => onDelete(a.id, `${a.name} v${a.version}`)}
                        >
                          Delete
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            {bench ? (
              <p className="mt-3 text-sm">
                Swap benchmark ({bench.rounds} rounds): cold {formatMs(bench.cold_ms)}, warm p50{" "}
                {formatMs(bench.warm_ms_p50)}, warm max {formatMs(bench.warm_ms_max)}, unload p50{" "}
                {formatMs(bench.unload_ms_p50)}.
              </p>
            ) : null}
            {evaluate.isError ? (
              <p className="mt-2 text-sm text-destructive">{evaluate.error.message}</p>
            ) : null}
            {evalJob ? (
              <div className="mt-3">
                <JobProgress
                  jobId={evalJob}
                  onDone={() => void evaluations.refetch()}
                  showLog={false}
                />
              </div>
            ) : null}
            {evaluations.data && evaluations.data.length > 0 ? (
              <div className="mt-4">
                <h3 className="mb-1 text-sm font-medium">Evaluations (held-out set)</h3>
                <table className="w-full text-sm">
                  <thead className="text-left text-muted-foreground">
                    <tr>
                      <th className="py-1">When</th>
                      <th>Candidate</th>
                      <th>n</th>
                      <th>Accuracy</th>
                      <th>Other</th>
                      <th>Latency p50</th>
                      <th>Cost / 1k</th>
                    </tr>
                  </thead>
                  <tbody>
                    {evaluations.data.slice(0, 12).map((e) => (
                      <tr key={e.id} className="border-t">
                        <td className="py-1 text-xs text-muted-foreground">
                          {new Date(e.created_at).toLocaleString()}
                        </td>
                        <td>
                          <Badge variant={e.candidate === "adapter" ? "default" : "outline"}>
                            {e.candidate}
                          </Badge>
                        </td>
                        <td className="tabular-nums">{String(e.metrics.n ?? "–")}</td>
                        <td className="tabular-nums">
                          {e.metrics.accuracy != null ? Number(e.metrics.accuracy).toFixed(2) : "–"}
                        </td>
                        <td className="text-xs">
                          {["macro_f1", "field_f1", "rouge_l"]
                            .filter((k) => e.metrics[k] != null)
                            .map((k) => `${k} ${Number(e.metrics[k]).toFixed(2)}`)
                            .join(" ")}
                        </td>
                        <td>
                          {e.metrics.latency_p50_ms != null
                            ? formatMs(Number(e.metrics.latency_p50_ms))
                            : "–"}
                        </td>
                        <td className="tabular-nums">
                          {e.metrics.cost_per_1k_usd != null
                            ? `$${Number(e.metrics.cost_per_1k_usd).toFixed(4)}`
                            : "–"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </CardContent>
        </Card>
        <RuntimePanel />
      </div>
    </div>
  );
}
