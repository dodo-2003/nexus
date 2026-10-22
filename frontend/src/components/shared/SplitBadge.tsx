/**
 * SplitBadge.tsx: colour-coded train / valid / held_out badge for examples (M2, M3).
 * Serves: M2 and M3 (the held-out rule is visible wherever examples are listed).
 * Connects: used by the task detail page and dataset previews.
 */
import { Badge } from "@/components/ui/badge";

interface SplitBadgeProps {
  split: "train" | "valid" | "held_out";
}

const STYLES = {
  train: "",
  valid: "bg-sky-600 text-white",
  held_out: "bg-amber-600 text-white",
} as const;

/** Badge with a tooltip-ish title explaining held-out. */
export function SplitBadge({ split }: SplitBadgeProps) {
  return (
    <Badge
      className={STYLES[split]}
      variant={split === "train" ? "secondary" : "default"}
      title={
        split === "held_out"
          ? "Reserved before synthesis; never trained on, only used for evaluation"
          : undefined
      }
    >
      {split === "held_out" ? "held out" : split}
    </Badge>
  );
}
