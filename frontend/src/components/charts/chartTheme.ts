/**
 * chartTheme.ts: the one place chart colours, axis and tooltip styles are defined, so every
 * chart looks the same in light and dark mode (plan: "every chart uses the shared wrappers").
 * Serves: M4 (loss), M8 (dashboard). Connects: imported by every file in components/charts/.
 */

/** Series colours map to the shadcn --chart-N tokens, which flip with the OS theme. */
export const SERIES_COLORS = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
] as const;

export const AXIS_STYLE = { fontSize: 11, fill: "var(--muted-foreground)" } as const;
export const GRID_STROKE = "var(--border)";

export const TOOLTIP_STYLE = {
  backgroundColor: "var(--popover)",
  border: "1px solid var(--border)",
  borderRadius: 6,
  color: "var(--popover-foreground)",
  fontSize: 12,
} as const;
