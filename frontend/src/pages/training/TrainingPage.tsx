/**
 * TrainingPage.tsx: the "Training" page. Proposal module: M4 QLoRA Training Engine.
 * Start a run (task, dataset, base model, preset) and list past runs with status, backend,
 * precision label, final loss and duration.
 * Connects: routed at /training; hooks in useTraining.ts, useTasks.ts, useDatasets.ts,
 * useHardware.ts (model catalogue), useHealth.ts (backend).
 */
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatMs } from "@/lib/format";

import { useDatasets } from "@/api/hooks/useDatasets";
import { useCatalogModels } from "@/api/hooks/useHardware";
import { useHealth } from "@/api/hooks/useHealth";
import { useTasks } from "@/api/hooks/useTasks";
import { useStartTraining, useTrainingRuns } from "@/api/hooks/useTraining";

/** Training page. */
export function TrainingPage() {
  const navigate = useNavigate();
  const health = useHealth();
  const tasks = useTasks();
  const [taskId, setTaskId] = useState("");
  const chosenTask = taskId || tasks.data?.[0]?.id || "";
  const datasets = useDatasets(chosenTask || undefined);
  const catalog = useCatalogModels();
  const runs = useTrainingRuns();
  const start = useStartTraining();
  const [datasetId, setDatasetId] = useState("");
  const [baseModel, setBaseModel] = useState("");
  const [preset, setPreset] = useState<"small" | "medium">("small");
  const [iters, setIters] = useState("");
  const backend = health.data?.backend ?? "mock";
  const chosenDataset = datasetId || datasets.data?.[0]?.id || "";

  function submit() {
    start.mutate(
      {
        task_id: chosenTask,
        dataset_id: chosenDataset,
        base_model: baseModel || null,
        backend: null,
        preset,
        iters: iters ? Number(iters) : null,
        seed: 42,
      },
      { onSuccess: (run) => navigate(`/training/${run.id}`) },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Training"
        module="M4"
        description="Fine-tune a LoRA adapter in a worker process. The precision label says whether it was QLoRA (mlx) or plain LoRA (torch)."
      />
      <Card>
        <CardHeader>
          <CardTitle>Start a run on the {backend} backend</CardTitle>
          <CardDescription>
            Defaults come from M1's preset for this machine. The cloud demo caps iterations at 30.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 md:grid-cols-5">
            <div className="space-y-1">
              <Label htmlFor="t-task">Task</Label>
              <NativeSelect
                id="t-task"
                value={chosenTask}
                onChange={(e) => {
                  setTaskId(e.target.value);
                  setDatasetId("");
                }}
              >
                {(tasks.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="t-dataset">Dataset</Label>
              <NativeSelect
                id="t-dataset"
                value={chosenDataset}
                onChange={(e) => setDatasetId(e.target.value)}
              >
                {(datasets.data ?? []).map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.n_train} train)
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="t-model">Base model</Label>
              <NativeSelect
                id="t-model"
                value={baseModel}
                onChange={(e) => setBaseModel(e.target.value)}
              >
                <option value="">M1 default</option>
                {(catalog.data ?? [])
                  .filter((m) =>
                    backend === "mlx"
                      ? m.mlx_repo
                      : backend === "torch"
                        ? m.hf_repo
                        : m.family === "mock",
                  )
                  .map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name}
                    </option>
                  ))}
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="t-preset">Preset</Label>
              <NativeSelect
                id="t-preset"
                value={preset}
                onChange={(e) => setPreset(e.target.value as "small" | "medium")}
              >
                <option value="small">small (fast)</option>
                <option value="medium">medium (rank 16, 2x iters)</option>
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="t-iters">Iterations (optional)</Label>
              <Input
                id="t-iters"
                type="number"
                min={1}
                value={iters}
                onChange={(e) => setIters(e.target.value)}
                placeholder="preset"
              />
            </div>
          </div>
          <Button onClick={submit} disabled={!chosenTask || !chosenDataset || start.isPending}>
            {start.isPending ? "Starting…" : "Start training"}
          </Button>
          {start.isError ? <p className="text-sm text-destructive">{start.error.message}</p> : null}
          {datasets.data && datasets.data.length === 0 && chosenTask ? (
            <p className="text-sm text-muted-foreground">
              This task has no dataset yet.{" "}
              <Link className="underline" to={`/datasets?task=${chosenTask}`}>
                Generate one
              </Link>
              .
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Runs</CardTitle>
          <CardDescription>{runs.data?.length ?? 0} run(s).</CardDescription>
        </CardHeader>
        <CardContent>
          {runs.data && runs.data.length > 0 ? (
            <table className="w-full text-sm">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th className="py-1">Run</th>
                  <th>Status</th>
                  <th>Backend / precision</th>
                  <th>Base model</th>
                  <th>Steps</th>
                  <th>Final loss</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {runs.data.map((r) => (
                  <tr key={r.id} className="border-t">
                    <td className="py-1.5">
                      <Link className="underline-offset-2 hover:underline" to={`/training/${r.id}`}>
                        {r.id.slice(0, 8)}
                      </Link>
                      <div className="text-xs text-muted-foreground">
                        {new Date(r.created_at).toLocaleString()}
                      </div>
                    </td>
                    <td>
                      <Badge variant={r.status === "failed" ? "destructive" : "secondary"}>
                        {r.status}
                      </Badge>
                    </td>
                    <td>
                      <Badge variant="outline">{r.backend}</Badge>{" "}
                      <span className="text-xs">{r.precision}</span>
                    </td>
                    <td className="text-xs">{r.base_model}</td>
                    <td className="tabular-nums">
                      {String(r.metrics.steps_completed ?? "–")} / {String(r.config.iters)}
                    </td>
                    <td className="tabular-nums">
                      {r.metrics.final_train_loss != null
                        ? Number(r.metrics.final_train_loss).toFixed(3)
                        : "–"}
                    </td>
                    <td>
                      {r.metrics.duration_s != null
                        ? formatMs(Number(r.metrics.duration_s) * 1000)
                        : "–"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-sm text-muted-foreground">No runs yet.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
