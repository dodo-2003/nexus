/**
 * DatasetsPage.tsx: the "Datasets" page. Proposal module: M3 Synthetic Data Engine.
 * Start a synthesis job (task, target size, teacher: local, endpoint or cloud), follow it live,
 * then browse datasets, their health reports and a preview of the records.
 * Connects: routed at /datasets (optional ?task=<id>); hooks in useDatasets.ts, useTasks.ts,
 * useJobs.ts; JobProgress shows the SSE stream.
 */
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { JobProgress } from "@/components/shared/JobProgress";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";

import {
  useDataset,
  useDatasetRecords,
  useDatasets,
  useGenerateDataset,
} from "@/api/hooks/useDatasets";
import { useTasks } from "@/api/hooks/useTasks";

import { HealthReportView } from "./HealthReportView";

type Teacher = "local" | "endpoint" | "cloud";

/** The Datasets page. */
export function DatasetsPage() {
  const [params] = useSearchParams();
  const tasks = useTasks();
  const datasets = useDatasets();
  const generate = useGenerateDataset();
  const [taskId, setTaskId] = useState(params.get("task") ?? "");
  const [target, setTarget] = useState("60");
  const [teacher, setTeacher] = useState<Teacher>("local");
  const [jobId, setJobId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const dataset = useDataset(selected);
  const records = useDatasetRecords(selected, "train");
  const chosenTask = taskId || tasks.data?.[0]?.id || "";

  function start() {
    generate.mutate(
      {
        task_id: chosenTask,
        target_size: Number(target) || 60,
        teacher,
        valid_fraction: 0.15,
        seed: 42,
      },
      { onSuccess: (job) => setJobId(job.id) },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Datasets"
        module="M3"
        description="Expand a task's examples into a curated training set with a health report."
      />
      <Card>
        <CardHeader>
          <CardTitle>Generate</CardTitle>
          <CardDescription>
            The teacher never sees held-out examples. Local teacher is free; the endpoint teacher is
            the OpenAI-compatible server in NEXUS_TEACHER_* (shots are scrubbed when it is not on
            this machine); the cloud teacher is a disclosed one-time cost (arrives with the cloud
            client in Phase 5).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 md:grid-cols-4">
            <div className="space-y-1 md:col-span-2">
              <Label htmlFor="g-task">Task</Label>
              <NativeSelect
                id="g-task"
                value={chosenTask}
                onChange={(e) => setTaskId(e.target.value)}
              >
                {(tasks.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} ({t.counts.train} train, {t.counts.held_out} held out)
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="g-target">Target size</Label>
              <Input
                id="g-target"
                type="number"
                min={5}
                value={target}
                onChange={(e) => setTarget(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="g-teacher">Teacher</Label>
              <NativeSelect
                id="g-teacher"
                value={teacher}
                onChange={(e) => setTeacher(e.target.value as Teacher)}
              >
                <option value="local">local (free)</option>
                <option value="endpoint">endpoint (NEXUS_TEACHER_* server)</option>
                <option value="cloud">cloud (one-time cost)</option>
              </NativeSelect>
            </div>
          </div>
          <Button onClick={start} disabled={!chosenTask || generate.isPending}>
            {generate.isPending ? "Starting…" : "Generate"}
          </Button>
          {generate.isError ? (
            <p className="text-sm text-destructive">{generate.error.message}</p>
          ) : null}
          {jobId ? (
            <JobProgress
              jobId={jobId}
              onDone={(result) => {
                void datasets.refetch();
                const id = result?.dataset_id;
                if (typeof id === "string") setSelected(id);
              }}
            />
          ) : null}
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Datasets</CardTitle>
            <CardDescription>{datasets.data?.length ?? 0} frozen snapshot(s).</CardDescription>
          </CardHeader>
          <CardContent>
            {datasets.data && datasets.data.length === 0 ? (
              <p className="text-sm text-muted-foreground">No datasets yet.</p>
            ) : null}
            {datasets.data && datasets.data.length > 0 ? (
              <table className="w-full text-sm">
                <thead className="text-left text-muted-foreground">
                  <tr>
                    <th className="py-1">Name</th>
                    <th>Train / valid / held out</th>
                    <th>Warnings</th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.data.map((d) => (
                    <tr
                      key={d.id}
                      className={`cursor-pointer border-t ${selected === d.id ? "bg-accent" : ""}`}
                      onClick={() => setSelected(d.id)}
                    >
                      <td className="py-1.5">
                        <div className="font-medium">{d.name}</div>
                        <div className="text-xs text-muted-foreground">
                          {new Date(d.created_at).toLocaleString()}
                        </div>
                      </td>
                      <td className="tabular-nums">
                        {d.n_train} / {d.n_valid} / {d.n_held_out}
                      </td>
                      <td>
                        {((d.health_report.warnings as string[] | undefined)?.length ?? 0) > 0 ? (
                          <Badge className="bg-amber-500 text-white">
                            {(d.health_report.warnings as string[]).length}
                          </Badge>
                        ) : (
                          <Badge variant="secondary">none</Badge>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Health report</CardTitle>
            <CardDescription>
              {dataset.data ? dataset.data.name : "Select a dataset."}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {dataset.data ? <HealthReportView report={dataset.data.health_report} /> : null}
            {records.data && records.data.length > 0 ? (
              <div>
                <h3 className="mb-1 text-sm font-medium">First training records</h3>
                <ul className="space-y-1 text-xs">
                  {records.data.slice(0, 8).map((r, i) => (
                    <li key={i} className="rounded bg-muted p-2">
                      <span className="text-muted-foreground">in:</span> {r.input}{" "}
                      <span className="text-muted-foreground">→</span>{" "}
                      <span className="font-mono">{r.output}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
