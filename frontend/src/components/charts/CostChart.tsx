/**
 * CostChart.tsx: cost per 1k requests, local (electricity estimate) vs cloud (token prices).
 * Serves: M8. Connects: fed by dashboard.cost_per_1k_local_usd / cost_per_1k_cloud_usd.
 */
import { Bar, BarChart, CartesianGrid, Cell, Tooltip, XAxis, YAxis } from "recharts";

import { ChartFrame } from "./ChartFrame";
import { AXIS_STYLE, GRID_STROKE, SERIES_COLORS, TOOLTIP_STYLE } from "./chartTheme";

interface CostChartProps {
  localUsd: number;
  cloudUsd: number;
}

/** Two bars; the gap is the argument of the proposal. */
export function CostChart({ localUsd, cloudUsd }: CostChartProps) {
  const data = [
    { name: "local (electricity)", usd: localUsd },
    { name: "cloud (tokens)", usd: cloudUsd },
  ];
  return (
    <ChartFrame empty={localUsd === 0 && cloudUsd === 0} emptyText="No cost data yet">
      <BarChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <CartesianGrid stroke={GRID_STROKE} strokeDasharray="3 3" />
        <XAxis dataKey="name" tick={AXIS_STYLE} />
        <YAxis tick={AXIS_STYLE} tickFormatter={(v: number) => `$${v}`} />
        <Tooltip
          contentStyle={TOOLTIP_STYLE}
          formatter={(v) => [`$${Number(v).toFixed(4)} per 1k`, "cost"]}
        />
        <Bar dataKey="usd" isAnimationActive={false}>
          <Cell fill={SERIES_COLORS[1]} />
          <Cell fill={SERIES_COLORS[0]} />
        </Bar>
      </BarChart>
    </ChartFrame>
  );
}
