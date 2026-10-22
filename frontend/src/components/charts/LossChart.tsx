/**
 * LossChart.tsx: training and validation loss over steps for one run (M4).
 * Serves: M4. Connects: fed by the run's stored metrics and/or live SSE points.
 */
import { CartesianGrid, Line, LineChart, Tooltip, XAxis, YAxis } from "recharts";

import { ChartFrame } from "./ChartFrame";
import { AXIS_STYLE, GRID_STROKE, SERIES_COLORS, TOOLTIP_STYLE } from "./chartTheme";

interface LossChartProps {
  /** [step, loss] pairs. */
  train: Array<[number, number]>;
  valid: Array<[number, number]>;
}

/** Two lines: train loss every step, valid loss where it was measured. */
export function LossChart({ train, valid }: LossChartProps) {
  const validByStep = new Map(valid.map(([s, v]) => [s, v]));
  const data = train.map(([step, loss]) => ({
    step,
    train: loss,
    valid: validByStep.get(step) ?? null,
  }));
  return (
    <ChartFrame
      empty={data.length === 0}
      emptyText="Loss appears as soon as the first step finishes"
    >
      <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
        <CartesianGrid stroke={GRID_STROKE} strokeDasharray="3 3" />
        <XAxis dataKey="step" tick={AXIS_STYLE} />
        <YAxis tick={AXIS_STYLE} domain={["auto", "auto"]} />
        <Tooltip contentStyle={TOOLTIP_STYLE} />
        <Line
          type="monotone"
          dataKey="train"
          name="train loss"
          stroke={SERIES_COLORS[0]}
          dot={false}
          isAnimationActive={false}
        />
        <Line
          type="monotone"
          dataKey="valid"
          name="valid loss"
          stroke={SERIES_COLORS[1]}
          dot
          connectNulls
          isAnimationActive={false}
        />
      </LineChart>
    </ChartFrame>
  );
}
