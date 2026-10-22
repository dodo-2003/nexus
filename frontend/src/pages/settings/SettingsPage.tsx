/**
 * SettingsPage.tsx: the "Settings" page. Proposal module: all.
 * What it will do: Backend preference, model catalogue, cloud provider key, escalation budget and the demo API key.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function SettingsPage() {
  return (
    <PagePlaceholder
      title="Settings"
      module="all"
      description="Backend preference, model catalogue, cloud provider key, escalation budget and the demo API key."
    />
  );
}
