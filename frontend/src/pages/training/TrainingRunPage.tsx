/**
 * TrainingRunPage.tsx: one training run (M4): live progress and log over SSE, the loss
 * chart, peak memory, duration, the recipe, cancel, and a link to the registered adapter.
 * Connects: routed at /training/:id; useTrainingRun, useJobEvents (via JobProgress),
 * useCancelTraining; LossChart from components/charts.
 */
import { Link, useParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { LossChart } from "@/components/charts/LossChart";
import { JobProgress } from "@/components/shared/JobProgress";
import { KeyValueTable } from "@/components/shared/KeyValueTable";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatBytes, formatMs } from "@/lib/format";

import { useJobEvents } from "@/api/hooks/useJobs";
import { useCancelTraining, useTrainingRun } from "@/api/hooks/useTraining";

/** Run detail. */
export function TrainingRunPage() {
  const { id = "" } = useParams();
  const run = useTrainingRun(id);
  const cancel = useCancelTraining();
  const r = run.data;
  const active = r?.status === "queued" || r?.status === "running";
  const live = useJobEvents(active && r?.job_id ? r.job_id : null);

  if (run.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (run.isError || !r) return <p className="text-destructive">Run not found.</p>;

  // Prefer the live points while running; fall back to the stored metrics afterwards.
  const stored = r.metrics as {
    train_loss?: Array<[number, number]>;
    valid_loss?: Array<[number, number]>;
    peak_memory_mb?: number;
    duration_s?: number;
    steps_completed?: number;
  };
  const liveTrain = live.points
    .filter((p) => typeof p.train_loss === "number")
    .map((p) => [Number(p.step), Number(p.train_loss)] as [number, number]);
  const liveValid = live.points
    .filter((p) => typeof p.valid_loss === "number")
    .map((p) => [Number(p.step), Number(p.valid_loss)] as [number, number]);
  const train =
    liveTrain.length > (stored.train_loss?.length ?? 0) ? liveTrain : (stored.train_loss ?? []);
  const valid =
    liveValid.length > (stored.valid_loss?.length ?? 0) ? liveValid : (stored.valid_loss ?? []);
  const peakLive = live.points.reduce((m, p) => Math.max(m, Number(p.peak_memory_mb ?? 0)), 0);
  const peak = Math.max(peakLive, stored.peak_memory_mb ?? 0);

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Run ${r.id.slice(0, 8)}`}
        module="M4"
        description={`${r.backend} · ${r.precision} · ${r.base_model}`}
        actions={
          <>
            {active ? (
              <Button
                variant="destructive"
                onClick={() => cancel.mutate(r.id)}
                disabled={cancel.isPending}
              >
                Cancel run
              </Button>
            ) : null}
            {r.adapter_id ? (
              <Button asChild variant="outline">
                <Link to="/adapters">View adapter</Link>
              </Button>
            ) : null}
          </>
        }
      />
      <div className="flex flex-wrap gap-2">
        <Badge variant={r.status === "failed" ? "destructive" : "secondary"}>{r.status}</Badge>
        {r.config.iters_capped ? (
          <Badge className="bg-amber-500 text-white">iterations capped by the demo</Badge>
        ) : null}
      </div>
      {r.error ? <p className="text-sm text-destructive whitespace-pre-wrap">{r.error}</p> : null}
      {active && r.job_id ? <JobProgress jobId={r.job_id} /> : null}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Loss</CardTitle>
            <CardDescription>
              Train loss every step; validation loss every few steps.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <LossChart train={train} valid={valid} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Numbers</CardTitle>
          </CardHeader>
          <CardContent>
            <KeyValueTable
              rows={[
                {
                  label: "Steps",
                  value: `${String(stored.steps_completed ?? train.length)} / ${String(r.config.iters)}`,
                },
                { label: "Peak memory", value: peak > 0 ? formatBytes(peak * 1024 * 1024) : "–" },
                {
                  label: "Duration",
                  value: stored.duration_s != null ? formatMs(stored.duration_s * 1000) : "–",
                },
                {
                  label: "Rank / alpha",
                  value: `${String(r.config.rank)} / ${String(r.config.alpha)}`,
                },
                { label: "Learning rate", value: String(r.config.learning_rate) },
                {
                  label: "Batch × seq",
                  value: `${String(r.config.batch_size)} × ${String(r.config.seq_len)}`,
                },
                { label: "LoRA layers", value: String(r.config.num_layers) },
                {
                  label: "Started",
                  value: r.started_at ? new Date(r.started_at).toLocaleString() : "–",
                },
              ]}
            />
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
