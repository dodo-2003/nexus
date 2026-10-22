/**
 * SandboxPage.tsx: the "Sandbox & Policy" page. Proposal module: M9.
 * What it will do: Study or Lab policy mode, run code in the subprocess sandbox, and verify the audit chain.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function SandboxPage() {
  return (
    <PagePlaceholder
      title="Sandbox & Policy"
      module="M9"
      description="Study or Lab policy mode, run code in the subprocess sandbox, and verify the audit chain."
    />
  );
}
