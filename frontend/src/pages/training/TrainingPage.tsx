/**
 * TrainingPage.tsx: the "Training" page. Proposal module: M4.
 * What it will do: Starts a LoRA run on a dataset and lists past runs.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function TrainingPage() {
  return (
    <PagePlaceholder
      title="Training"
      module="M4"
      description="Starts a LoRA run on a dataset and lists past runs."
    />
  );
}
