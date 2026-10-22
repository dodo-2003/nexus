/**
 * separator.tsx: shadcn/ui "separator" component, copied into the repo so anyone can read and edit it.
 * Serves: every page (shared UI primitive). Connects: imported as `@/components/ui/separator`.
 * Source: https://ui.shadcn.com/docs/components/separator (new-york style, Tailwind v4).
 */
import * as React from "react";
import { cn } from "cn";
import { Separator as SeparatorPrimitive } from "radix-ui";

function Separator({
  className,
  orientation = "horizontal",
  decorative = true,
  ...props
}: React.ComponentProps<typeof SeparatorPrimitive.Root>) {
  return (
    <SeparatorPrimitive.Root
      data-slot="separator"
      decorative={decorative}
      orientation={orientation}
      className={cn(
        "shrink-0 bg-border data-[orientation=horizontal]:h-px data-[orientation=horizontal]:w-full data-[orientation=vertical]:h-full data-[orientation=vertical]:w-px",
        className,
      )}
      {...props}
    />
  );
}

export { Separator };
