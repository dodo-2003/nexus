/**
 * RuntimePanel.tsx: the M5 runtime card: resident base, attached adapter, swap latency, cache.
 * Serves: M5 Multi-Adapter Runtime (swap latency is a headline number in the proposal).
 * Connects: useRuntime() polls GET /api/v1/runtime; rendered by the Adapters page.
 */
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { KeyValueTable } from "@/components/shared/KeyValueTable";
import { formatBytes, formatMs } from "@/lib/format";

import { useRuntime } from "@/api/hooks/useRuntime";

/** Runtime status card. */
export function RuntimePanel() {
  const runtime = useRuntime();
  const r = runtime.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Runtime</CardTitle>
        <CardDescription>
          One resident base model; adapters are swapped per request.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!r ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : (
          <KeyValueTable
            rows={[
              { label: "Backend", value: <Badge variant="secondary">{r.backend}</Badge> },
              {
                label: "Resident base",
                value: r.model_loaded ? (r.model_id ?? "?") : "not loaded yet (loads on first use)",
              },
              {
                label: "Base load time",
                value: r.load_time_ms == null ? "–" : formatMs(r.load_time_ms),
              },
              { label: "Attached adapter", value: r.loaded_adapter_id ?? "none (generalist)" },
              {
                label: "Last swap",
                value: r.last_swap_ms == null ? "no swaps yet" : formatMs(r.last_swap_ms),
              },
              {
                label: "Swap p50",
                value:
                  r.swap_p50_ms == null
                    ? "–"
                    : `${formatMs(r.swap_p50_ms)} over ${r.swap_count} swaps`,
              },
              {
                label: "Warm adapters",
                value: `${r.warm_adapters.length} of ${r.cache_size} cached (LRU)`,
              },
              {
                label: "Model memory",
                value: r.memory_mb > 0 ? formatBytes(r.memory_mb * 1024 * 1024) : "unknown",
              },
            ]}
          />
        )}
      </CardContent>
    </Card>
  );
}
