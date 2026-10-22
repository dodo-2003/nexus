/**
 * NativeSelect.tsx: a styled native <select>. Plain HTML keeps forms simple and testable.
 * Serves: all pages with dropdowns. Connects: used by Hardware, Settings and later pages.
 */
import type { SelectHTMLAttributes } from "react";
import { cn } from "cn";

type NativeSelectProps = SelectHTMLAttributes<HTMLSelectElement>;

/** A <select> that matches the shadcn input look. */
export function NativeSelect({ className, children, ...props }: NativeSelectProps) {
  return (
    <select
      className={cn(
        "h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-xs",
        "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 outline-none",
        "dark:bg-input/30",
        className,
      )}
      {...props}
    >
      {children}
    </select>
  );
}
