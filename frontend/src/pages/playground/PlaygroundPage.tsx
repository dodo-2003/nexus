/**
 * PlaygroundPage.tsx: the "Playground" page. Proposal module: M6 + M7.
 * What it will do: Chat against /v1/chat/completions with route chip, confidence meter and redaction diff.
 * Connects: routed from src/routes.tsx; data comes only through hooks in src/api/hooks/.
 */
import { PagePlaceholder } from "@/components/shared/PagePlaceholder";

/** Placeholder until its phase lands; see docs/MODULES.md. */
export function PlaygroundPage() {
  return (
    <PagePlaceholder
      title="Playground"
      module="M6 + M7"
      description="Chat against /v1/chat/completions with route chip, confidence meter and redaction diff."
    />
  );
}
