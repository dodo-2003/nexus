/**
 * PagePlaceholder.tsx: a one-card stand-in used by pages whose module is not built yet.
 * Serves: whichever module the page names. Connects: pages render it until Phase N fills
 * them in; keeps the sidebar navigation honest about what exists.
 */
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

interface PagePlaceholderProps {
  title: string;
  module: string;
  description: string;
}

/** Title, module tag and one sentence saying what the page will do. */
export function PagePlaceholder({ title, module, description }: PagePlaceholderProps) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          {title} <span className="text-sm font-normal text-muted-foreground">({module})</span>
        </CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="text-sm text-muted-foreground">
        This page is a placeholder from Phase 0. See docs/MODULES.md for the build status.
      </CardContent>
    </Card>
  );
}
