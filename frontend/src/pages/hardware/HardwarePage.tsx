/**
 * HardwarePage.tsx: the "Hardware" page. Proposal module: M1 Hardware Autopilot.
 * Shows the machine profile and tier, M1's recommended model and preset with the predicted
 * peak memory, a "will model X fit?" checker with what-if overrides, and the catalogue.
 * Connects: routed from src/routes.tsx; data via src/api/hooks/useHardware.ts only.
 */
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { FitBadge } from "@/components/shared/FitBadge";
import { KeyValueTable } from "@/components/shared/KeyValueTable";
import { PageHeader } from "@/components/shared/PageHeader";

import { useCatalogModels, useHardwareProfile } from "@/api/hooks/useHardware";
import type { Feasibility } from "@/api/hooks/useHardware";

import { FeasibilityView } from "./FeasibilityView";
import { FitChecker } from "./FitChecker";

/** Human text for the tier chip. */
const TIER_HELP: Record<string, string> = {
  entry: "8 to 16 GB: 0.5B to 1.5B specialists, teacher is remote or adapters are imported",
  mid: "32 to 48 GB: 3B specialists, 7B to 14B local teacher",
  bench: "128 GB: the complete loop with no cloud dependency",
};

/** The Hardware page. */
export function HardwarePage() {
  const profile = useHardwareProfile();
  const catalog = useCatalogModels();

  if (profile.isPending) return <Skeleton className="h-64 w-full" />;
  if (profile.isError || !profile.data)
    return <p className="text-destructive">Could not load the hardware profile.</p>;

  const p = profile.data;
  const rec = p.recommended_config as {
    model_id: string;
    backend: string;
    feasibility: Feasibility;
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Hardware"
        module="M1"
        description="What this machine can run, and what M1 recommends training on it."
      />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>This machine</CardTitle>
            <CardDescription>
              Tier <Badge>{p.tier}</Badge> · {TIER_HELP[p.tier]}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <KeyValueTable
              rows={[
                { label: "Chip", value: p.chip },
                { label: "Platform", value: `${p.platform} ${p.os_version}` },
                { label: "CPU cores", value: p.cpu_cores },
                {
                  label: "Unified memory",
                  value: `${p.total_memory_gb} GB total, ${p.available_memory_gb} GB free`,
                },
                {
                  label: "GPU",
                  value: p.gpu
                    ? `${p.gpu}${p.gpu_memory_gb ? ` (${p.gpu_memory_gb} GB)` : ""}`
                    : "none",
                },
                { label: "Free disk", value: `${p.free_disk_gb} GB` },
                {
                  label: "Backend",
                  value: (
                    <span>
                      running <Badge variant="secondary">{p.backend_selected}</Badge> · ideal{" "}
                      <Badge variant="outline">{p.backend_ideal}</Badge> · available:{" "}
                      {Object.entries(p.backends_available)
                        .filter(([, ok]) => ok)
                        .map(([name]) => name)
                        .join(", ")}
                    </span>
                  ),
                },
              ]}
            />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Recommended for {rec.backend}</CardTitle>
            <CardDescription>
              Largest catalogue model whose predicted peak memory fits, with the tier preset.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <FeasibilityView feasibility={rec.feasibility} />
          </CardContent>
        </Card>
      </div>

      <FitChecker models={catalog.data ?? []} defaultBackend={p.backend_ideal} />

      <Card>
        <CardHeader>
          <CardTitle>Model catalogue</CardTitle>
          <CardDescription>
            Licences recorded per model. Verdicts are for the ideal backend ({p.backend_ideal}).
          </CardDescription>
        </CardHeader>
        <CardContent>
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="py-1">Model</th>
                <th>Params</th>
                <th>Quant</th>
                <th>Resident</th>
                <th>Min tier</th>
                <th>Licence</th>
                <th>Fit</th>
              </tr>
            </thead>
            <tbody>
              {(catalog.data ?? []).map((m) => (
                <tr key={m.id} className="border-t">
                  <td className="py-1.5">
                    <div className="font-medium">{m.display_name}</div>
                    <div className="text-xs text-muted-foreground">{m.notes}</div>
                  </td>
                  <td>{m.params_b}B</td>
                  <td>{m.quant_bits}-bit</td>
                  <td>{m.resident_memory_gb} GB</td>
                  <td>{m.min_tier}</td>
                  <td className="max-w-40 truncate" title={m.licence}>
                    {m.licence}
                  </td>
                  <td>
                    <FitBadge fits={m.fits} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
    </div>
  );
}
