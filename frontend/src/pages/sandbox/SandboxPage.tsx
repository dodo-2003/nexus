/**
 * SandboxPage.tsx: the "Sandbox & Policy" page. Proposal module: M9.
 * Policy cards (Study / Lab, activate), a run-code box with output and a badge saying where it
 * ran (container or subprocess isolation), and the audit log with a "verify chain" button that
 * reports the first tampered row if any.
 * Connects: routed at /sandbox; hooks in src/api/hooks/useSandbox.ts. When the server reports
 * sandbox_execution=false (public demos), the Run button is disabled and says why.
 */
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatMs } from "@/lib/format";

import { useHealth } from "@/api/hooks/useHealth";

import {
  useActivatePolicy,
  useAudit,
  useExecute,
  usePolicies,
  useVerifyAudit,
} from "@/api/hooks/useSandbox";

/** The Sandbox & Policy page. */
export function SandboxPage() {
  const policies = usePolicies();
  const activate = useActivatePolicy();
  const run = useExecute();
  const audit = useAudit();
  const verify = useVerifyAudit();
  // Public demos switch execution off on the server; reflect that before anyone clicks Run.
  const executionOff = useHealth().data?.sandbox_execution === false;
  const [code, setCode] = useState('print("hello from the sandbox")\n');
  const active = policies.data?.find((p) => p.is_active);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Sandbox & Policy"
        module="M9"
        description="An institution sets the policy explicitly. Study Mode explains; Lab Mode runs code in a sandbox and audits every run."
        actions={
          active ? (
            <Badge variant={active.mode === "lab" ? "default" : "secondary"}>{active.name}</Badge>
          ) : null
        }
      />
      <div className="grid gap-4 md:grid-cols-2">
        {(policies.data ?? []).map((p) => (
          <Card key={p.id} className={p.is_active ? "border-primary" : ""}>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                {p.name} <Badge variant="outline">{p.mode}</Badge>{" "}
                {p.is_active ? <Badge>active</Badge> : null}
              </CardTitle>
              <CardDescription>
                {String((p.rules as { description?: string }).description ?? "")}
              </CardDescription>
            </CardHeader>
            <CardContent className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                execution{" "}
                {(p.rules as { allow_code_execution?: boolean }).allow_code_execution
                  ? "on"
                  : "off"}{" "}
                · timeout {String((p.rules as { max_timeout_s?: number }).max_timeout_s ?? "–")} s ·
                network {String((p.rules as { network?: string }).network ?? "none")}
              </span>
              <Button
                size="xs"
                variant="outline"
                disabled={p.is_active || activate.isPending}
                onClick={() => activate.mutate(p.id)}
              >
                Activate
              </Button>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Run code</CardTitle>
          <CardDescription>
            Python, no network, temp directory, 10 s. Refused in Study Mode (and that refusal is
            audited).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Textarea
            aria-label="Code"
            className="font-mono"
            rows={6}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          <Button
            onClick={() => run.mutate({ code, language: "python", timeout_s: 10 })}
            disabled={run.isPending || executionOff}
          >
            {run.isPending ? "Running…" : "Run"}
          </Button>
          {executionOff ? (
            <p className="text-sm text-muted-foreground">
              Code execution is turned off on this server. Public demos keep it off because the v0
              sandbox runs code on the host machine; run NEXUS locally to try Lab Mode.
            </p>
          ) : null}
          {run.isError ? <p className="text-sm text-destructive">{run.error.message}</p> : null}
          {run.data ? (
            <div className="space-y-1 text-sm">
              <div className="text-xs text-muted-foreground">
                <Badge variant="outline">{run.data.isolation} isolation</Badge> exit{" "}
                {run.data.exit_code ?? "killed"} · {formatMs(run.data.duration_ms)} · policy{" "}
                {run.data.policy} · audit #{run.data.audit_seq}
                {run.data.timed_out ? " · timed out" : ""}
              </div>
              <pre className="rounded bg-muted p-2 text-xs">{run.data.stdout || "(no output)"}</pre>
              {run.data.stderr ? (
                <pre className="rounded bg-destructive/10 p-2 text-xs">{run.data.stderr}</pre>
              ) : null}
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Audit log</CardTitle>
          <CardDescription>
            Each row's hash covers its content and the previous hash; verify walks the chain.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-3">
            <Button variant="outline" onClick={() => verify.mutate()} disabled={verify.isPending}>
              Verify chain
            </Button>
            {verify.data ? (
              verify.data.ok ? (
                <Badge className="bg-emerald-600 text-white">
                  intact · {verify.data.length} rows
                </Badge>
              ) : (
                <Badge variant="destructive">tampered at row {verify.data.first_bad_seq}</Badge>
              )
            ) : null}
          </div>
          {audit.data && audit.data.length > 0 ? (
            <table className="w-full text-sm">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th className="py-1">#</th>
                  <th>When</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Payload</th>
                  <th>Hash</th>
                </tr>
              </thead>
              <tbody>
                {audit.data.map((r) => (
                  <tr key={r.id} className="border-t align-top">
                    <td className="py-1 tabular-nums">{r.seq}</td>
                    <td className="text-xs text-muted-foreground">
                      {new Date(r.created_at).toLocaleString()}
                    </td>
                    <td className="text-xs">{r.actor}</td>
                    <td>
                      <Badge variant="outline">{r.action}</Badge>
                    </td>
                    <td
                      className="max-w-md truncate font-mono text-xs"
                      title={JSON.stringify(r.payload)}
                    >
                      {JSON.stringify(r.payload)}
                    </td>
                    <td className="font-mono text-xs">{r.hash.slice(0, 12)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="text-sm text-muted-foreground">No audit rows yet.</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
