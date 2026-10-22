/**
 * DashboardPage.tsx: the "Dashboard" page. Proposal module: M8 Evaluation Harness and
 * Dashboard. Cards: requests served locally, cloud spend avoided, active adapters, latest
 * evaluation delta. Charts: route share over time, cost per 1k (local vs cloud), base vs
 * adapter quality per task. Also routing precision, privacy stats, and the honest list of
 * tasks where the adapter lost. Seeded demo rows are labelled.
 * Connects: routed at /; useDashboardSummary in src/api/hooks/useDashboard.ts.
 */
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { CostChart } from "@/components/charts/CostChart";
import { QualityCompareChart } from "@/components/charts/QualityCompareChart";
import { RouteShareChart } from "@/components/charts/RouteShareChart";
import { PageHeader } from "@/components/shared/PageHeader";
import { formatPercent, formatUsd } from "@/lib/format";

import { useDashboardSummary } from "@/api/hooks/useDashboard";

/** The Dashboard. */
export function DashboardPage() {
  const summary = useDashboardSummary();
  if (summary.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (summary.isError || !summary.data)
    return <p className="text-destructive">Could not load the dashboard.</p>;
  const s = summary.data;
  const precision = s.dispatch_precision as {
    accuracy?: number;
    macro_precision?: number;
    macro_recall?: number;
    n_examples?: number;
  };
  const privacy = s.privacy as {
    escalated?: number;
    redactions_total?: number;
    leakage_rate?: number;
    escalation_refused?: number;
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        module="M8"
        description={`Backend ${s.backend} on ${s.model ?? "no model"}. ${s.seeded_requests > 0 ? `${s.seeded_requests} of the request rows are seeded demo data.` : ""}`}
      />
      {s.startup_warnings.length > 0 ? (
        <div className="rounded-md border border-amber-400 bg-amber-50 p-3 text-sm dark:bg-amber-950">
          {s.startup_warnings.map((w) => (
            <p key={w}>{w}</p>
          ))}
        </div>
      ) : null}

      <div className="grid gap-4 md:grid-cols-4">
        <StatCard
          label="Served locally"
          value={formatPercent(s.local_share)}
          hint={`${s.requests_local} of ${s.requests_total} requests`}
        />
        <StatCard
          label="Cloud spend avoided"
          value={formatUsd(s.cloud_spend_avoided_usd)}
          hint={`actual cloud spend ${formatUsd(s.cloud_spend_usd)}`}
        />
        <StatCard label="Active adapters" value={String(s.active_adapters)} hint="one per task" />
        <StatCard
          label="Latest evaluation"
          value={
            s.latest_eval?.delta != null
              ? `${s.latest_eval.delta >= 0 ? "+" : ""}${(s.latest_eval.delta * 100).toFixed(0)} pts`
              : "–"
          }
          hint={
            s.latest_eval
              ? `${s.latest_eval.task}: adapter ${s.latest_eval.adapter} vs base ${s.latest_eval.base} (${s.latest_eval.metric})`
              : "run one from Adapters"
          }
          tone={s.latest_eval?.delta != null && s.latest_eval.delta < 0 ? "bad" : "good"}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Route share, last 14 days</CardTitle>
            <CardDescription>
              Specialist and generalist stay on the machine; cloud is escalation.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <RouteShareChart data={s.route_share_over_time} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Cost per 1k requests</CardTitle>
            <CardDescription>
              Local is an electricity estimate from measured latency; cloud is token prices.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <CostChart localUsd={s.cost_per_1k_local_usd} cloudUsd={s.cost_per_1k_cloud_usd} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Base vs adapter on held-out examples</CardTitle>
            <CardDescription>
              {s.honest_losses.length > 0
                ? `The adapter lost on: ${s.honest_losses.map((p) => p.task).join(", ")}. That is reported on purpose.`
                : "Per task, the primary metric for its type."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <QualityCompareChart data={s.quality_by_task} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Routing and privacy</CardTitle>
            <CardDescription>
              Dispatch precision on held-out examples; redaction and leakage over the log.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-3 text-sm">
            <Metric
              label="Routing accuracy"
              value={precision.accuracy != null ? formatPercent(precision.accuracy) : "–"}
            />
            <Metric
              label="Macro precision / recall"
              value={
                precision.macro_precision != null
                  ? `${formatPercent(precision.macro_precision)} / ${formatPercent(precision.macro_recall ?? 0)}`
                  : "–"
              }
            />
            <Metric label="Escalated" value={String(privacy.escalated ?? 0)} />
            <Metric label="Escalation refused" value={String(privacy.escalation_refused ?? 0)} />
            <Metric
              label="Placeholders substituted"
              value={String(privacy.redactions_total ?? 0)}
            />
            <Metric
              label="Leakage rate"
              value={privacy.leakage_rate != null ? formatPercent(privacy.leakage_rate) : "–"}
              tone={privacy.leakage_rate ? "bad" : "good"}
            />
          </CardContent>
        </Card>
      </div>
      <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
        {Object.entries(s.requests_by_route).map(([route, n]) => (
          <Badge key={route} variant="outline">
            {route}: {n}
          </Badge>
        ))}
      </div>
    </div>
  );
}

interface StatCardProps {
  label: string;
  value: string;
  hint: string;
  tone?: "good" | "bad";
}

function StatCard({ label, value, hint, tone }: StatCardProps) {
  return (
    <Card>
      <CardContent className="pt-4">
        <div className="text-xs text-muted-foreground">{label}</div>
        <div className={`text-2xl font-semibold ${tone === "bad" ? "text-destructive" : ""}`}>
          {value}
        </div>
        <div className="text-xs text-muted-foreground">{hint}</div>
      </CardContent>
    </Card>
  );
}

interface MetricProps {
  label: string;
  value: string;
  tone?: "good" | "bad";
}

function Metric({ label, value, tone }: MetricProps) {
  return (
    <div>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={`font-medium ${tone === "bad" ? "text-destructive" : ""}`}>{value}</div>
    </div>
  );
}
