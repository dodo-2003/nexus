/**
 * useDatasets.ts: hooks for M3 datasets (list, detail, preview records, start generation).
 * Serves: M3. Connects: /api/v1/datasets/*; the generation job is followed with useJobEvents.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type Dataset = components["schemas"]["DatasetOut"];
export type GenerateIn = components["schemas"]["GenerateIn"];
export type DatasetRecord = components["schemas"]["DatasetRecordOut"];

/** Datasets, newest first, optionally for one task. */
export function useDatasets(taskId?: string) {
  return useQuery({
    queryKey: ["datasets", taskId ?? "all"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/datasets", {
        params: { query: taskId ? { task_id: taskId } : {} },
      });
      if (error) throw new Error("could not load datasets");
      return data;
    },
  });
}

/** One dataset with its health report. */
export function useDataset(datasetId: string | null) {
  return useQuery({
    queryKey: ["datasets", "one", datasetId],
    enabled: datasetId !== null,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/datasets/{dataset_id}", {
        params: { path: { dataset_id: datasetId ?? "" } },
      });
      if (error) throw new Error("could not load the dataset");
      return data;
    },
  });
}

/** Preview records of one split. */
export function useDatasetRecords(datasetId: string | null, split: "train" | "valid") {
  return useQuery({
    queryKey: ["datasets", "records", datasetId, split],
    enabled: datasetId !== null,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/datasets/{dataset_id}/records", {
        params: { path: { dataset_id: datasetId ?? "" }, query: { split, limit: 20 } },
      });
      if (error) throw new Error("could not load records");
      return data;
    },
  });
}

/** Start a synthesis job; returns the job row. */
export function useGenerateDataset() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: GenerateIn) => {
      const { data, error } = await api.POST("/api/v1/datasets/generate", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["jobs"] }),
  });
}
