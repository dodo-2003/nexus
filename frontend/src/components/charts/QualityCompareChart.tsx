/**
 * QualityCompareChart.tsx: base vs adapter (vs cloud) on each task's held-out set (M8).
 * Serves: M8 (the honest dashboard: a losing adapter shows as a shorter bar).
 * Connects: fed by dashboard.quality_by_task.
 */
import { Bar, BarChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from "recharts";

import { ChartFrame } from "./ChartFrame";
import { AXIS_STYLE, GRID_STROKE, SERIES_COLORS, TOOLTIP_STYLE } from "./chartTheme";

interface QualityCompareChartProps {
  data: Array<{
    task: string;
    metric: string;
    base: number | null;
    adapter: number | null;
    cloud: number | null;
  }>;
}

/** Grouped bars per task. */
export function QualityCompareChart({ data }: QualityCompareChartProps) {
  const rows = data.map((d) => ({
    task: `${d.task} (${d.metric})`,
    base: d.base ?? 0,
    adapter: d.adapter ?? 0,
    cloud: d.cloud ?? undefined,
  }));
  return (
    <ChartFrame
      empty={rows.length === 0}
      emptyText="No evaluations yet: run one from the Adapters page"
    >
      <BarChart data={rows} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
        <CartesianGrid stroke={GRID_STROKE} strokeDasharray="3 3" />
        <XAxis dataKey="task" tick={AXIS_STYLE} />
        <YAxis tick={AXIS_STYLE} domain={[0, 1]} />
        <Tooltip contentStyle={TOOLTIP_STYLE} />
        <Legend />
        <Bar dataKey="base" fill={SERIES_COLORS[2]} isAnimationActive={false} />
        <Bar dataKey="adapter" fill={SERIES_COLORS[1]} isAnimationActive={false} />
        <Bar dataKey="cloud" fill={SERIES_COLORS[0]} isAnimationActive={false} />
      </BarChart>
    </ChartFrame>
  );
}
