/**
 * UnderstudyPage.tsx: the "Understudy" page. Proposal module: M2 Understudy Mode.
 * Setup card (point your app at the proxy URL), capture on/off with a red recording badge,
 * the captured-traffic table with inspect / redact / delete / promote-to-task.
 * Connects: routed at /understudy; hooks in src/api/hooks/useUnderstudy.ts.
 */
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatUsd } from "@/lib/format";

import { useTasks } from "@/api/hooks/useTasks";
import {
  useCaptureActions,
  useCaptures,
  useUnderstudySettings,
  useUpdateUnderstudy,
} from "@/api/hooks/useUnderstudy";

/** The Understudy page. */
export function UnderstudyPage() {
  const settings = useUnderstudySettings();
  const update = useUpdateUnderstudy();
  const captures = useCaptures();
  const tasks = useTasks();
  const actions = useCaptureActions();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(null);
  const [targetTask, setTargetTask] = useState("");
  const [newTask, setNewTask] = useState("");
  const [upstream, setUpstream] = useState<string | null>(null);
  const [key, setKey] = useState("");

  const s = settings.data;
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  function promote() {
    const body = targetTask
      ? {
          capture_ids: [...selected],
          task_id: targetTask,
          new_task_name: null,
          new_task_type: null,
        }
      : {
          capture_ids: [...selected],
          task_id: null,
          new_task_name: newTask || "Captured task",
          new_task_type: "generate",
        };
    actions.promote.mutate(body, { onSuccess: () => setSelected(new Set()) });
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Understudy"
        module="M2"
        description="Keep using the paid API you already use; NEXUS sits in between and, only when you say so, records the traffic as training data."
        actions={
          s?.capture_enabled ? (
            <Badge className="bg-red-600 text-white">● recording</Badge>
          ) : (
            <Badge variant="outline">not recording</Badge>
          )
        }
      />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Setup</CardTitle>
            <CardDescription>
              Change the base URL in your app; keep your own API key (it is forwarded, not stored).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div>
              Point your app at <code className="rounded bg-muted px-1">{s?.proxy_url ?? "…"}</code>
            </div>
            <pre className="rounded bg-muted p-2 text-xs">{`OPENAI_BASE_URL=${s?.proxy_url ?? "http://localhost:8000/proxy/v1"}\nOPENAI_API_KEY=<your existing key>`}</pre>
            <div className="space-y-1">
              <Label htmlFor="us-upstream">Forward to (upstream)</Label>
              <div className="flex gap-2">
                <Input
                  id="us-upstream"
                  value={upstream ?? s?.upstream_base_url ?? ""}
                  onChange={(e) => setUpstream(e.target.value)}
                />
                <Button
                  variant="outline"
                  disabled={upstream === null || update.isPending}
                  onClick={() =>
                    upstream !== null &&
                    update.mutate(
                      { upstream_base_url: upstream },
                      { onSuccess: () => setUpstream(null) },
                    )
                  }
                >
                  Save
                </Button>
              </div>
            </div>
            <div className="space-y-1">
              <Label htmlFor="us-key">
                Upstream key (optional, write-only; used when the app sends none)
              </Label>
              <div className="flex gap-2">
                <Input
                  id="us-key"
                  type="password"
                  placeholder={s?.upstream_api_key_set ? "stored" : "not set"}
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
                <Button
                  variant="outline"
                  disabled={!key || update.isPending}
                  onClick={() =>
                    update.mutate({ upstream_api_key: key }, { onSuccess: () => setKey("") })
                  }
                >
                  Store
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Capture</CardTitle>
            <CardDescription>
              Opt-in. While on, every chat completion through the proxy is recorded locally.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex items-center gap-3">
              <Switch
                id="us-capture"
                checked={Boolean(s?.capture_enabled)}
                onCheckedChange={(v) => update.mutate({ capture_enabled: v })}
              />
              <Label htmlFor="us-capture">
                {s?.capture_enabled ? "Recording traffic" : "Not recording"}
              </Label>
            </div>
            <p className="text-sm text-muted-foreground">
              {s?.captures_total ?? 0} capture(s) stored. Inspect, redact or delete any of them
              below.
            </p>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Captured traffic</CardTitle>
          <CardDescription>
            Select rows to promote them into a task's examples (the held-out share is reserved
            automatically).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1">
              <Label htmlFor="us-task">Promote to task</Label>
              <NativeSelect
                id="us-task"
                className="w-64"
                value={targetTask}
                onChange={(e) => setTargetTask(e.target.value)}
              >
                <option value="">new task…</option>
                {(tasks.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </NativeSelect>
            </div>
            {!targetTask ? (
              <div className="space-y-1">
                <Label htmlFor="us-new">New task name</Label>
                <Input
                  id="us-new"
                  className="w-56"
                  value={newTask}
                  onChange={(e) => setNewTask(e.target.value)}
                  placeholder="Captured replies"
                />
              </div>
            ) : null}
            <Button disabled={selected.size === 0 || actions.promote.isPending} onClick={promote}>
              Promote {selected.size} selected
            </Button>
            {actions.promote.data ? (
              <span className="text-sm text-muted-foreground">
                Added {actions.promote.data.added}, held out{" "}
                {actions.promote.data.held_out_reserved}.
              </span>
            ) : null}
            {actions.promote.isError ? (
              <span className="text-sm text-destructive">{actions.promote.error.message}</span>
            ) : null}
          </div>
          {captures.data && captures.data.length > 0 ? (
            <table className="w-full text-sm">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th />
                  <th className="py-1">When</th>
                  <th>Model</th>
                  <th>Input</th>
                  <th>Output</th>
                  <th>Cost</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {captures.data.map((c) => (
                  <tr key={c.id} className="border-t align-top">
                    <td className="py-1.5">
                      <input
                        type="checkbox"
                        aria-label={`select ${c.id}`}
                        checked={selected.has(c.id)}
                        onChange={() => toggle(c.id)}
                      />
                    </td>
                    <td className="text-xs text-muted-foreground">
                      {new Date(c.created_at).toLocaleString()}
                    </td>
                    <td className="text-xs">
                      {c.model} {c.is_redacted ? <Badge variant="outline">redacted</Badge> : null}{" "}
                      {c.task_id ? <Badge variant="secondary">promoted</Badge> : null}
                    </td>
                    <td className="max-w-xs truncate" title={c.input_preview}>
                      {c.input_preview}
                    </td>
                    <td className="max-w-xs truncate" title={c.output_preview}>
                      {c.output_preview}
                    </td>
                    <td>{formatUsd(c.cost_usd)}</td>
                    <td className="space-x-1 whitespace-nowrap">
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => setOpen(open === c.id ? null : c.id)}
                      >
                        Inspect
                      </Button>
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={c.is_redacted}
                        onClick={() => actions.redact.mutate(c.id)}
                      >
                        Redact
                      </Button>
                      <Button
                        size="xs"
                        variant="destructive"
                        onClick={() => {
                          if (window.confirm("Delete this capture?")) actions.remove.mutate(c.id);
                        }}
                      >
                        Delete
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-sm text-muted-foreground">Nothing captured yet.</p>
          )}
          {open ? (
            <pre className="max-h-80 overflow-auto rounded bg-muted p-2 text-xs">
              {JSON.stringify(
                captures.data?.find((c) => c.id === open),
                null,
                2,
              )}
            </pre>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
