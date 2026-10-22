/**
 * FitBadge.tsx: colour-coded verdict from M1's feasibility predictor.
 * Serves: M1. Connects: used by the Hardware page tables and the Settings model list.
 */
import { Badge } from "@/components/ui/badge";

interface FitBadgeProps {
  fits: "fits" | "fits_slowly" | "does_not_fit" | null | undefined;
}

const LABELS = {
  fits: { text: "fits", className: "bg-emerald-600 text-white" },
  fits_slowly: { text: "fits slowly", className: "bg-amber-500 text-white" },
  does_not_fit: { text: "does not fit", className: "bg-destructive text-white" },
} as const;

/** "fits" / "fits slowly" / "does not fit", or a muted dash when not applicable. */
export function FitBadge({ fits }: FitBadgeProps) {
  if (!fits) return <span className="text-muted-foreground">–</span>;
  const { text, className } = LABELS[fits];
  return <Badge className={className}>{text}</Badge>;
}
