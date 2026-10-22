/**
 * PageHeader.tsx: the title row every page starts with (title, module tag, optional actions).
 * Serves: all modules. Connects: used by every page in src/pages/.
 */
import type { ReactNode } from "react";

interface PageHeaderProps {
  title: string;
  module: string;
  description?: string;
  actions?: ReactNode;
}

/** Consistent page heading so the ten pages look like one app. */
export function PageHeader({ title, module, description, actions }: PageHeaderProps) {
  return (
    <div className="mb-6 flex items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          {title} <span className="text-sm font-normal text-muted-foreground">{module}</span>
        </h1>
        {description ? <p className="mt-1 text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
