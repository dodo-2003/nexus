/**
 * HardwarePage.tsx: the "Hardware" page. Proposal module: M1.
 * What it will do: Profiles this machine, recommends a base model and configuration, and checks whether a model fits.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function HardwarePage() {
  return (
    <PagePlaceholder
      title="Hardware"
      module="M1"
      description="Profiles this machine, recommends a base model and configuration, and checks whether a model fits."
    />
  );
}
