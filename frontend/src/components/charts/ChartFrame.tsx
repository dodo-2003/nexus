/**
 * ChartFrame.tsx: responsive container with a fixed height and an empty-state message.
 * Serves: all charts. Connects: wraps Recharts charts in components/charts/*.
 */
import type { ReactElement } from "react";
import { ResponsiveContainer } from "recharts";

interface ChartFrameProps {
  height?: number;
  empty?: boolean;
  emptyText?: string;
  children: ReactElement;
}

/** Keeps every chart the same height and shows a message instead of an empty plot. */
export function ChartFrame({
  height = 220,
  empty = false,
  emptyText = "No data yet",
  children,
}: ChartFrameProps) {
  if (empty) {
    return (
      <div
        className="flex items-center justify-center text-sm text-muted-foreground"
        style={{ height }}
      >
        {emptyText}
      </div>
    );
  }
  return (
    <div style={{ width: "100%", height }}>
      <ResponsiveContainer width="100%" height="100%">
        {children}
      </ResponsiveContainer>
    </div>
  );
}
