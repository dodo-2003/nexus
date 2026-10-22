/**
 * BackendBadge.tsx: shows which ML backend (mlx / torch / mock) and model the API is running.
 * Serves: M1 Hardware Autopilot (its selection is what this badge displays).
 * Connects: useHealth() polls GET /api/v1/health; rendered in the sidebar by App.tsx.
 */
import { Badge } from "@/components/ui/badge";

import { useHealth } from "@/api/hooks/useHealth";

/** Small status pill: backend name, model, and a red/green dot for API reachability. */
export function BackendBadge() {
  const health = useHealth();
  if (health.isError || !health.data) {
    return (
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span className="size-2 rounded-full bg-destructive" aria-hidden />
        API unreachable
      </div>
    );
  }
  const { backend, model_loaded: model } = health.data;
  return (
    <div className="flex flex-col gap-1 text-xs">
      <div className="flex items-center gap-2">
        <span className="size-2 rounded-full bg-emerald-500" aria-hidden />
        <Badge variant="secondary">{backend}</Badge>
      </div>
      <span className="truncate text-muted-foreground" title={model ?? "no model loaded"}>
        {model ?? "no model loaded"}
      </span>
    </div>
  );
}
