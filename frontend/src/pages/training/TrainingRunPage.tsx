/**
 * TrainingRunPage.tsx: the "Training run" page. Proposal module: M4.
 * What it will do: Live log stream, loss chart, peak memory and a cancel button for one run.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function TrainingRunPage() {
  return (
    <PagePlaceholder
      title="Training run"
      module="M4"
      description="Live log stream, loss chart, peak memory and a cancel button for one run."
    />
  );
}
