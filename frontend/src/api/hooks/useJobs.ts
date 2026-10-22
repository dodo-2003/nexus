/**
 * useJobs.ts: follow a background job (M3 synthesis, M4 training, M8 evaluation).
 * `useJob` polls the row; `useJobEvents` opens the SSE stream and accumulates progress and
 * log lines in React state so any page can show live progress.
 * Serves: M3, M4, M8 (jobs). Connects: GET /api/v1/jobs/{id}, GET /api/v1/jobs/{id}/events,
 * POST /api/v1/jobs/{id}/cancel.
 */
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, apiUrl } from "../client";
import type { components } from "../schema";

export type Job = components["schemas"]["JobOut"];

export interface JobLive {
  status: "connecting" | "running" | "succeeded" | "failed" | "cancelled";
  progress: number;
  message: string;
  logs: string[];
  result: Record<string, unknown> | null;
  error: string | null;
  /** Extra fields a progress event carried (step, train_loss, ...), for charts. */
  points: Array<Record<string, unknown>>;
}

interface SseEvent {
  job_id: string;
  type: "progress" | "log" | "done" | "error" | "cancelled";
  data: Record<string, unknown>;
  ts: number;
}

const INITIAL: JobLive = {
  status: "connecting",
  progress: 0,
  message: "",
  logs: [],
  result: null,
  error: null,
  points: [],
};

/** Poll one job row (every 2 s while it runs). */
export function useJob(jobId: string | null) {
  return useQuery({
    queryKey: ["jobs", jobId],
    enabled: jobId !== null,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/jobs/{job_id}", {
        params: { path: { job_id: jobId ?? "" } },
      });
      if (error) throw new Error("could not load the job");
      return data;
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 2_000 : false;
    },
  });
}

/** Subscribe to a job's SSE stream; returns live progress, logs, result and error. */
export function useJobEvents(jobId: string | null): JobLive {
  const [live, setLive] = useState<JobLive>(INITIAL);
  const queryClient = useQueryClient();
  const sourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    if (!jobId) return;
    // Reset in the effect's own event handlers only: the first message arrives quickly.
    const source = new EventSource(apiUrl(`/api/v1/jobs/${jobId}/events`));
    sourceRef.current = source;
    const handle = (event: MessageEvent<string>) => {
      const parsed = JSON.parse(event.data) as SseEvent;
      setLive((prev) => {
        const next: JobLive = {
          ...prev,
          status: prev.status === "connecting" ? "running" : prev.status,
        };
        switch (parsed.type) {
          case "progress":
            next.progress = Number(parsed.data.progress ?? prev.progress);
            next.message = String(parsed.data.message ?? prev.message);
            if ("step" in parsed.data || "train_loss" in parsed.data) {
              next.points = [...prev.points, parsed.data];
            }
            break;
          case "log":
            next.logs = [...prev.logs, String(parsed.data.line ?? "")].slice(-2000);
            break;
          case "done":
            next.status = "succeeded";
            next.progress = 1;
            next.result = (parsed.data.result as Record<string, unknown>) ?? null;
            break;
          case "error":
            next.status = "failed";
            next.error = String(parsed.data.error ?? "job failed");
            break;
          case "cancelled":
            next.status = "cancelled";
            break;
        }
        return next;
      });
      if (parsed.type === "done" || parsed.type === "error" || parsed.type === "cancelled") {
        source.close();
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      }
    };
    for (const type of ["progress", "log", "done", "error", "cancelled"]) {
      source.addEventListener(type, handle as EventListener);
    }
    source.onerror = () => {
      // The browser retries on its own; nothing to do unless the job is over.
    };
    return () => {
      source.close();
      sourceRef.current = null;
      setLive(INITIAL);
    };
  }, [jobId, queryClient]);

  return live;
}

/** Cancel a job. */
export function useCancelJob() {
  return useMutation({
    mutationFn: async (jobId: string) => {
      const { data, error } = await api.POST("/api/v1/jobs/{job_id}/cancel", {
        params: { path: { job_id: jobId } },
      });
      if (error) throw new Error("cancel failed");
      return data;
    },
  });
}
