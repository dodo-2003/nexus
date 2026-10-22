/**
 * ConfidenceMeter.tsx: shows the v0 confidence signal (mean token log-prob) against the
 * threshold, so a reader sees why a request did or did not escalate (M6).
 * Serves: M6. Connects: Playground replies; threshold from the dispatch settings.
 */
interface ConfidenceMeterProps {
  value: number | null | undefined;
  threshold: number;
}

/** A small bar from -3 (guessing) to 0 (sure) with the threshold marked. */
export function ConfidenceMeter({ value, threshold }: ConfidenceMeterProps) {
  if (value == null)
    return <span className="text-xs text-muted-foreground">no confidence (cloud answer)</span>;
  const clamp = (v: number) => Math.max(0, Math.min(1, (v + 3) / 3));
  const pct = clamp(value) * 100;
  const mark = clamp(threshold) * 100;
  const ok = value >= threshold;
  return (
    <div
      className="flex items-center gap-2 text-xs"
      title={`mean log-prob ${value.toFixed(3)}; threshold ${threshold}`}
    >
      <div className="relative h-2 w-28 rounded bg-muted">
        <div
          className={`h-2 rounded ${ok ? "bg-emerald-500" : "bg-amber-500"}`}
          style={{ width: `${pct}%` }}
        />
        <div
          className="absolute top-[-2px] h-3 w-0.5 bg-foreground/60"
          style={{ left: `${mark}%` }}
          aria-hidden
        />
      </div>
      <span className="tabular-nums">{value.toFixed(2)}</span>
      <span className="text-muted-foreground">{ok ? "confident" : "unsure"}</span>
    </div>
  );
}
