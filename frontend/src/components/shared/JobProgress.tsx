/**
 * JobProgress.tsx: live progress for a background job: bar, message, status, cancel, log.
 * Serves: M3, M4, M8 (every long job shows progress and can be cancelled, per the plan).
 * Connects: useJobEvents (SSE) and useCancelJob; used by the Datasets and Training pages.
 */
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";

import { useCancelJob, useJobEvents } from "@/api/hooks/useJobs";
import type { JobLive } from "@/api/hooks/useJobs";

interface JobProgressProps {
  jobId: string;
  /** Called once with the result when the job succeeds. */
  onDone?: (result: Record<string, unknown> | null) => void;
  showLog?: boolean;
}

const STATUS_VARIANT: Record<
  JobLive["status"],
  "secondary" | "default" | "destructive" | "outline"
> = {
  connecting: "outline",
  running: "secondary",
  succeeded: "default",
  failed: "destructive",
  cancelled: "outline",
};

/** Progress card for one job. */
export function JobProgress({ jobId, onDone, showLog = true }: JobProgressProps) {
  const live = useJobEvents(jobId);
  const cancel = useCancelJob();
  const notifiedRef = useRef<string | null>(null);
  const [logOpen, setLogOpen] = useState(false);

  // Tell the parent once per job, after render (never during it).
  useEffect(() => {
    if (live.status === "succeeded" && notifiedRef.current !== jobId) {
      notifiedRef.current = jobId;
      onDone?.(live.result);
    }
  }, [live.status, live.result, jobId, onDone]);

  const running = live.status === "connecting" || live.status === "running";
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="flex items-center gap-2 text-sm">
        <Badge variant={STATUS_VARIANT[live.status]}>{live.status}</Badge>
        <span className="flex-1 truncate text-muted-foreground">{live.message || "…"}</span>
        <span className="tabular-nums">{Math.round(live.progress * 100)}%</span>
        {running ? (
          <Button size="xs" variant="outline" onClick={() => cancel.mutate(jobId)}>
            Cancel
          </Button>
        ) : null}
      </div>
      <Progress value={live.progress * 100} />
      {live.error ? <p className="text-sm text-destructive">{live.error}</p> : null}
      {showLog && live.logs.length > 0 ? (
        <div>
          <button
            type="button"
            className="text-xs text-muted-foreground underline"
            onClick={() => setLogOpen((o) => !o)}
          >
            {logOpen ? "Hide log" : `Show log (${live.logs.length} lines)`}
          </button>
          {logOpen ? (
            <pre className="mt-1 max-h-64 overflow-auto rounded bg-muted p-2 text-xs">
              {live.logs.join("\n")}
            </pre>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
