/**
 * DashboardPage.tsx: the "Dashboard" page. Proposal module: M8.
 * What it will do: Requests served locally, cloud spend avoided, active adapters and the latest evaluation delta.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function DashboardPage() {
  return (
    <PagePlaceholder
      title="Dashboard"
      module="M8"
      description="Requests served locally, cloud spend avoided, active adapters and the latest evaluation delta."
    />
  );
}
