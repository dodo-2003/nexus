/**
 * AdaptersPage.tsx: the "Adapters" page. Proposal module: M5.
 * What it will do: Registered specialists with version, size and evaluation summary; activate, export, import; runtime panel.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function AdaptersPage() {
  return (
    <PagePlaceholder
      title="Adapters"
      module="M5"
      description="Registered specialists with version, size and evaluation summary; activate, export, import; runtime panel."
    />
  );
}
