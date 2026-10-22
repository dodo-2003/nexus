/**
 * useTraining.ts: hooks for M4 training runs (list, detail, start, cancel).
 * Serves: M4. Connects: /api/v1/training/runs/*; progress comes from the run's job over SSE
 * (useJobEvents).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type TrainingRun = components["schemas"]["TrainingRunOut"];
export type TrainingRunIn = components["schemas"]["TrainingRunIn"];

/** Runs, newest first. */
export function useTrainingRuns(taskId?: string) {
  return useQuery({
    queryKey: ["training", "runs", taskId ?? "all"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/training/runs", {
        params: { query: taskId ? { task_id: taskId } : {} },
      });
      if (error) throw new Error("could not load training runs");
      return data;
    },
    refetchInterval: 5_000,
  });
}

/** One run; polls while it is queued or running. */
export function useTrainingRun(runId: string | undefined) {
  return useQuery({
    queryKey: ["training", "run", runId],
    enabled: Boolean(runId),
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/training/runs/{run_id}", {
        params: { path: { run_id: runId ?? "" } },
      });
      if (error) throw new Error("could not load the run");
      return data;
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 3_000 : false;
    },
  });
}

/** Start a run. */
export function useStartTraining() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: TrainingRunIn) => {
      const { data, error } = await api.POST("/api/v1/training/runs", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["training"] }),
  });
}

/** Cancel a run (kills the worker within two seconds). */
export function useCancelTraining() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (runId: string) => {
      const { data, error } = await api.POST("/api/v1/training/runs/{run_id}/cancel", {
        params: { path: { run_id: runId } },
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["training"] }),
  });
}
