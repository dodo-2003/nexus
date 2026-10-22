/**
 * TaskDetailPage.tsx: one task (M2): counts per split, the compiled spec, the examples table
 * with split badges, add / upload / delete examples, and a link to generate a dataset.
 * Connects: routed at /tasks/:id; hooks in src/api/hooks/useTasks.ts.
 */
import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";
import { SplitBadge } from "@/components/shared/SplitBadge";

import {
  useAddExamples,
  useDeleteExample,
  useTask,
  useTaskExamples,
  useUploadExamples,
} from "@/api/hooks/useTasks";

/** Task detail. */
export function TaskDetailPage() {
  const { id = "" } = useParams();
  const task = useTask(id);
  const [split, setSplit] = useState<string>("");
  const examples = useTaskExamples(id, split || undefined);
  const add = useAddExamples(id);
  const upload = useUploadExamples(id);
  const remove = useDeleteExample(id);
  const fileInput = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState({ input: "", output: "" });

  if (task.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (task.isError || !task.data) return <p className="text-destructive">Task not found.</p>;
  const t = task.data;
  const spec = t.spec as { system_prompt?: string; generation_prompt?: string };

  return (
    <div className="space-y-6">
      <PageHeader
        title={t.name}
        module="M2"
        description={t.description}
        actions={
          <Button asChild>
            <Link to={`/datasets?task=${t.id}`}>Generate dataset →</Link>
          </Button>
        }
      />
      <div className="flex flex-wrap gap-2 text-sm">
        <Badge variant="outline">{t.task_type}</Badge>
        <Badge variant="secondary">{t.status}</Badge>
        <span className="text-muted-foreground">
          {t.counts.train} train · {t.counts.valid} valid · {t.counts.held_out} held out
        </span>
        {t.output_schema.labels ? (
          <span className="text-muted-foreground">
            labels: {(t.output_schema.labels as string[]).join(", ")}
          </span>
        ) : null}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Specialist system prompt</CardTitle>
            <CardDescription>What the fine-tuned model is told on every request.</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="whitespace-pre-wrap rounded bg-muted p-3 text-xs">
              {spec.system_prompt ?? "(none yet: created without the questionnaire)"}
            </pre>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Teacher generation prompt</CardTitle>
            <CardDescription>
              What M3 tells the teacher model when inventing new examples.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="whitespace-pre-wrap rounded bg-muted p-3 text-xs">
              {spec.generation_prompt ?? "(none)"}
            </pre>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Examples</CardTitle>
          <CardDescription>
            Real examples get 20 % (at least 2) reserved as held-out before any synthesis. Synthetic
            ones are never held out.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex-1">
              <Input
                aria-label="New example input"
                placeholder="input"
                value={draft.input}
                onChange={(e) => setDraft((d) => ({ ...d, input: e.target.value }))}
              />
            </div>
            <div className="flex-1">
              <Input
                aria-label="New example output"
                placeholder="output"
                value={draft.output}
                onChange={(e) => setDraft((d) => ({ ...d, output: e.target.value }))}
              />
            </div>
            <Button
              variant="outline"
              disabled={!draft.input.trim() || !draft.output.trim() || add.isPending}
              onClick={() =>
                add.mutate([draft], { onSuccess: () => setDraft({ input: "", output: "" }) })
              }
            >
              Add
            </Button>
            <input
              ref={fileInput}
              type="file"
              accept=".json,.jsonl,.csv"
              className="hidden"
              aria-label="Upload examples file"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) upload.mutate(file);
                e.target.value = "";
              }}
            />
            <Button variant="outline" onClick={() => fileInput.current?.click()}>
              {upload.isPending ? "Uploading…" : "Upload JSON / JSONL / CSV"}
            </Button>
            <NativeSelect
              aria-label="Filter by split"
              className="w-40"
              value={split}
              onChange={(e) => setSplit(e.target.value)}
            >
              <option value="">all splits</option>
              <option value="train">train</option>
              <option value="valid">valid</option>
              <option value="held_out">held out</option>
            </NativeSelect>
          </div>
          {add.isError ? <p className="text-sm text-destructive">{add.error.message}</p> : null}
          {upload.isError ? (
            <p className="text-sm text-destructive">{upload.error.message}</p>
          ) : null}
          {upload.data ? (
            <p className="text-sm text-muted-foreground">
              Added {upload.data.added}, held out {upload.data.held_out_reserved}, skipped{" "}
              {upload.data.skipped_duplicates} duplicates.
            </p>
          ) : null}
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="py-1">Input</th>
                <th>Output</th>
                <th>Source</th>
                <th>Split</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(examples.data ?? []).map((e) => (
                <tr key={e.id} className="border-t align-top">
                  <td className="max-w-md py-1.5 pr-3">{e.input}</td>
                  <td className="max-w-xs pr-3 font-mono text-xs">{e.output}</td>
                  <td>
                    <Badge variant="outline">{e.source}</Badge>
                  </td>
                  <td>
                    <SplitBadge split={e.split} />
                  </td>
                  <td className="text-right">
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => {
                        if (window.confirm("Remove this example?")) remove.mutate(e.id);
                      }}
                    >
                      Remove
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {examples.data && examples.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">No examples in this split.</p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
