/**
 * RouteShareChart.tsx: stacked bars of requests per route per day (M6 via M8 dashboard).
 * Serves: M8. Connects: fed by dashboard.route_share_over_time.
 */
import { Bar, BarChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from "recharts";

import { ChartFrame } from "./ChartFrame";
import { AXIS_STYLE, GRID_STROKE, SERIES_COLORS, TOOLTIP_STYLE } from "./chartTheme";

interface RouteShareChartProps {
  data: Array<{ day: string; specialist: number; generalist: number; cloud: number }>;
}

/** Specialist, generalist and cloud stacked per day. */
export function RouteShareChart({ data }: RouteShareChartProps) {
  const empty = data.every((d) => d.specialist + d.generalist + d.cloud === 0);
  return (
    <ChartFrame empty={empty} emptyText="No requests yet: chat in the Playground">
      <BarChart
        data={data.map((d) => ({ ...d, day: d.day.slice(5) }))}
        margin={{ top: 8, right: 16, bottom: 8, left: 0 }}
      >
        <CartesianGrid stroke={GRID_STROKE} strokeDasharray="3 3" />
        <XAxis dataKey="day" tick={AXIS_STYLE} />
        <YAxis tick={AXIS_STYLE} allowDecimals={false} />
        <Tooltip contentStyle={TOOLTIP_STYLE} />
        <Legend />
        <Bar dataKey="specialist" stackId="r" fill={SERIES_COLORS[1]} isAnimationActive={false} />
        <Bar dataKey="generalist" stackId="r" fill={SERIES_COLORS[2]} isAnimationActive={false} />
        <Bar dataKey="cloud" stackId="r" fill={SERIES_COLORS[0]} isAnimationActive={false} />
      </BarChart>
    </ChartFrame>
  );
}
