/**
 * label.tsx: shadcn/ui "label" component, copied into the repo so anyone can read and edit it.
 * Serves: every page (shared UI primitive). Connects: imported as `@/components/ui/label`.
 * Source: https://ui.shadcn.com/docs/components/label (new-york style, Tailwind v4).
 */
import * as React from "react";
import { cn } from "cn";
import { Label as LabelPrimitive } from "radix-ui";

function Label({ className, ...props }: React.ComponentProps<typeof LabelPrimitive.Root>) {
  return (
    <LabelPrimitive.Root
      data-slot="label"
      className={cn(
        "flex items-center gap-2 text-sm leading-none font-medium select-none group-data-[disabled=true]:pointer-events-none group-data-[disabled=true]:opacity-50 peer-disabled:cursor-not-allowed peer-disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export { Label };
