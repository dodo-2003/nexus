/**
 * TasksPage.tsx: the "Tasks" page. Proposal module: M2.
 * What it will do: Lists tasks and creates new ones through the Blueprint questionnaire.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function TasksPage() {
  return (
    <PagePlaceholder
      title="Tasks"
      module="M2"
      description="Lists tasks and creates new ones through the Blueprint questionnaire."
    />
  );
}
