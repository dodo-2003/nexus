/**
 * UnderstudyPage.tsx: the "Understudy" page. Proposal module: M2.
 * What it will do: Point your app at the capture proxy, toggle recording, inspect and promote captured traffic.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function UnderstudyPage() {
  return (
    <PagePlaceholder
      title="Understudy"
      module="M2"
      description="Point your app at the capture proxy, toggle recording, inspect and promote captured traffic."
    />
  );
}
