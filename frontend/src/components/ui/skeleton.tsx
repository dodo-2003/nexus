/**
 * skeleton.tsx: shadcn/ui "skeleton" component, copied into the repo so anyone can read and edit it.
 * Serves: every page (shared UI primitive). Connects: imported as `@/components/ui/skeleton`.
 * Source: https://ui.shadcn.com/docs/components/skeleton (new-york style, Tailwind v4).
 */
import { cn } from "cn";

function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      className={cn("animate-pulse rounded-md bg-accent", className)}
      {...props}
    />
  );
}

export { Skeleton };
