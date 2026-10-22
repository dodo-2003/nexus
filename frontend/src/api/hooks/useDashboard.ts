/**
 * useDashboard.ts: the dashboard summary (M8) and evaluations.
 * Serves: M8. Connects: GET /api/v1/dashboard/summary, /api/v1/evaluations, POST /api/v1/evaluations.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type DashboardSummary = components["schemas"]["DashboardSummaryOut"];
export type QualityPoint = components["schemas"]["QualityPoint"];
export type Evaluation = components["schemas"]["EvaluationOut"];
export type ExampleResult = components["schemas"]["ExampleResultOut"];

/** Cards and chart series. */
export function useDashboardSummary() {
  return useQuery({
    queryKey: ["dashboard"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/dashboard/summary");
      if (error) throw new Error("could not load the dashboard");
      return data;
    },
    refetchInterval: 15_000,
  });
}

/** Evaluations, newest first. */
export function useEvaluations(taskId?: string) {
  return useQuery({
    queryKey: ["evaluations", taskId ?? "all"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/evaluations", {
        params: { query: taskId ? { task_id: taskId } : {} },
      });
      if (error) throw new Error("could not load evaluations");
      return data;
    },
  });
}

/** Per-example results of one evaluation. */
export function useEvaluationExamples(evaluationId: string | null) {
  return useQuery({
    queryKey: ["evaluations", "examples", evaluationId],
    enabled: evaluationId !== null,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/evaluations/{evaluation_id}/examples", {
        params: { path: { evaluation_id: evaluationId ?? "" } },
      });
      if (error) throw new Error("could not load examples");
      return data;
    },
  });
}

/** Start an evaluation job (base vs adapter by default). */
export function useStartEvaluation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: {
      task_id: string;
      adapter_id?: string | null;
      candidates?: Array<"base" | "adapter" | "cloud">;
    }) => {
      const { data, error } = await api.POST("/api/v1/evaluations", {
        body: {
          task_id: body.task_id,
          adapter_id: body.adapter_id ?? null,
          candidates: body.candidates ?? ["base", "adapter"],
          max_examples: 200,
        },
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["evaluations"] });
      void queryClient.invalidateQueries({ queryKey: ["adapters"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}
