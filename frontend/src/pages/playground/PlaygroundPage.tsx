/**
 * PlaygroundPage.tsx: the "Playground" page. Proposal modules: M6 Confidence Dispatcher and
 * M7 Privacy Firewall. A chat against /v1/chat/completions with a model selector (auto,
 * generalist, adapter), a hard-local toggle, and for every reply: route chip, confidence
 * meter, redaction diff, refusal reason, latency and cost. The dispatch log sits below.
 * Connects: routed at /playground; hooks in src/api/hooks/useChat.ts.
 */
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ConfidenceMeter } from "@/components/shared/ConfidenceMeter";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";
import { RedactionDiff } from "@/components/shared/RedactionDiff";
import { RouteChip } from "@/components/shared/RouteChip";
import { formatMs, formatUsd } from "@/lib/format";

import { useChat, useChatModels, useDispatchSettings, useRequests } from "@/api/hooks/useChat";
import type { XNexus } from "@/api/hooks/useChat";

interface Turn {
  role: "user" | "assistant";
  content: string;
  x?: XNexus;
}

/** The Playground. */
export function PlaygroundPage() {
  const models = useChatModels();
  const settings = useDispatchSettings();
  const chat = useChat();
  const log = useRequests(15);
  const [model, setModel] = useState("auto");
  const [hardLocal, setHardLocal] = useState(false);
  const [draft, setDraft] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const threshold = settings.data?.confidence_threshold ?? -1;

  function send() {
    const content = draft.trim();
    if (!content) return;
    const history = [...turns, { role: "user" as const, content }];
    setTurns(history);
    setDraft("");
    chat.mutate(
      {
        model,
        messages: history.map((t) => ({ role: t.role, content: t.content })),
        max_tokens: 256,
        temperature: 0,
        stream: false,
        stop: null,
        hard_local: hardLocal,
      },
      {
        onSuccess: (data) => {
          setTurns((ts) => [
            ...ts,
            { role: "assistant", content: data.choices[0]?.message.content ?? "", x: data.x_nexus },
          ]);
        },
      },
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Playground"
        module="M6 + M7"
        description="Every reply shows which way it went: specialist, generalist or cloud, and what the cloud would have seen."
        actions={
          <>
            <div className="flex items-center gap-2">
              <Label htmlFor="pg-model" className="text-xs">
                Model
              </Label>
              <NativeSelect
                id="pg-model"
                className="w-56"
                value={model}
                onChange={(e) => setModel(e.target.value)}
              >
                {(models.data ?? []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.id} ({m.nexus_kind})
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="flex items-center gap-2">
              <Switch id="pg-hard" checked={hardLocal} onCheckedChange={setHardLocal} />
              <Label htmlFor="pg-hard" className="text-xs">
                Hard-local
              </Label>
            </div>
          </>
        }
      />

      <Card>
        <CardContent className="space-y-3">
          {turns.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              Try a support message ("My invoice was charged twice"), something unrelated, and one
              with an email address and a phone number.
            </p>
          ) : null}
          {turns.map((t, i) => (
            <div key={i} className={t.role === "user" ? "flex justify-end" : "flex justify-start"}>
              <div
                className={`max-w-3xl rounded-lg px-3 py-2 text-sm ${t.role === "user" ? "bg-primary text-primary-foreground" : "bg-muted"}`}
              >
                <p className="whitespace-pre-wrap">{t.content}</p>
                {t.x ? (
                  <ReplyMeta x={t.x} threshold={threshold} original={turns[i - 1]?.content ?? ""} />
                ) : null}
              </div>
            </div>
          ))}
          {chat.isPending ? <p className="text-xs text-muted-foreground">thinking…</p> : null}
          {chat.isError ? <p className="text-sm text-destructive">{chat.error.message}</p> : null}
          <div className="flex gap-2">
            <Textarea
              aria-label="Message"
              placeholder="Type a message…"
              value={draft}
              rows={2}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
            />
            <Button onClick={send} disabled={chat.isPending || !draft.trim()}>
              Send
            </Button>
            <Button variant="outline" onClick={() => setTurns([])} disabled={turns.length === 0}>
              Clear
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Dispatch log</CardTitle>
          <CardDescription>
            {settings.data
              ? `Budget used today: ${settings.data.budget_used_today} of ${settings.data.escalation_budget_per_day} · hard-local ${settings.data.hard_local ? "on" : "off"} · classifier knows ${settings.data.classifier_tasks} task(s)`
              : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {log.data && log.data.items.length > 0 ? (
            <table className="w-full text-sm">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th className="py-1">When</th>
                  <th>Input</th>
                  <th>Route</th>
                  <th>Match</th>
                  <th>Confidence</th>
                  <th>Redactions</th>
                  <th>Latency</th>
                  <th>Cost</th>
                </tr>
              </thead>
              <tbody>
                {log.data.items.map((r) => (
                  <tr key={r.id} className="border-t">
                    <td className="py-1 text-xs text-muted-foreground">
                      {new Date(r.created_at).toLocaleTimeString()}
                    </td>
                    <td className="max-w-xs truncate" title={r.input_preview}>
                      {r.input_preview}
                    </td>
                    <td>
                      <RouteChip route={r.route} />{" "}
                      {r.escalation_refused ? (
                        <Badge variant="outline">refused: {r.refusal_reason}</Badge>
                      ) : null}
                    </td>
                    <td className="tabular-nums">{r.task_match_score?.toFixed(2) ?? "–"}</td>
                    <td className="tabular-nums">{r.confidence?.toFixed(2) ?? "–"}</td>
                    <td className="tabular-nums">
                      {r.redaction_count}
                      {r.leak_count > 0 ? ` (leaks ${r.leak_count})` : ""}
                    </td>
                    <td>{formatMs(r.latency_ms)}</td>
                    <td>{formatUsd(r.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-sm text-muted-foreground">No requests yet.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

interface ReplyMetaProps {
  x: XNexus;
  threshold: number;
  original: string;
}

/** The x_nexus block rendered under a reply. */
function ReplyMeta({ x, threshold, original }: ReplyMetaProps) {
  return (
    <div className="mt-2 space-y-2 border-t pt-2">
      <div className="flex flex-wrap items-center gap-2">
        <RouteChip route={x.route} adapter={x.adapter} />
        {x.task ? (
          <Badge variant="outline">
            task {x.task} · {x.task_match_score?.toFixed(2)}
          </Badge>
        ) : null}
        <ConfidenceMeter value={x.confidence} threshold={threshold} />
        {x.escalation_refused ? (
          <Badge variant="destructive">kept local: {x.refusal_reason}</Badge>
        ) : null}
        <span className="text-xs text-muted-foreground">
          {formatMs(x.latency_ms)}
          {x.swap_ms > 0 ? ` · swap ${formatMs(x.swap_ms)}` : ""} · {formatUsd(x.cost_usd)} ·{" "}
          {x.backend}
        </span>
      </div>
      {x.redactions > 0 && x.redacted_preview ? (
        <RedactionDiff original={original} redacted={x.redacted_preview} />
      ) : null}
    </div>
  );
}
