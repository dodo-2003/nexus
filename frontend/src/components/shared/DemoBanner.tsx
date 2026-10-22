/**
 * DemoBanner.tsx: the honest banner for the cloud demo ("CPU backend on a 135M model").
 * Serves: M8 Evaluation (honest reporting) and plan section 6 (cloud demo rules).
 * Connects: reads demo_mode and backend from GET /api/v1/health via useHealth(); App.tsx
 * renders it above every page. Renders nothing when the API is not in demo mode.
 */
import { useHealth } from "@/api/hooks/useHealth";

/** Banner shown only when the API reports demo mode. */
export function DemoBanner() {
  const health = useHealth();
  if (!health.data?.demo_mode) return null;
  return (
    <div className="border-b bg-amber-100 px-6 py-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-100">
      Demo instance: <strong>{health.data.backend}</strong> backend on{" "}
      <strong>{health.data.model_loaded ?? "a tiny model"}</strong>. Real QLoRA runs happen on Apple
      Silicon.
    </div>
  );
}
