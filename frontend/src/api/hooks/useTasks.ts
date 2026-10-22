/**
 * useTasks.ts: hooks for tasks, examples and the Blueprint questionnaire (M2).
 * Serves: M2. Connects: /api/v1/tasks/*; used by the Tasks pages and the task wizard.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";

export type Task = components["schemas"]["TaskOut"];
export type TaskExample = components["schemas"]["ExampleOut"];
export type BlueprintIn = components["schemas"]["BlueprintIn"];
export type ExampleIn = components["schemas"]["ExampleIn"];
export type ImportResult = components["schemas"]["ExamplesImportOut"];

/** All tasks with counts. */
export function useTasks() {
  return useQuery({
    queryKey: ["tasks"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/tasks");
      if (error) throw new Error("could not load tasks");
      return data;
    },
  });
}

/** One task by id or slug. */
export function useTask(taskId: string | undefined) {
  return useQuery({
    queryKey: ["tasks", taskId],
    enabled: Boolean(taskId),
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: taskId ?? "" } },
      });
      if (error) throw new Error("could not load the task");
      return data;
    },
  });
}

/** Live examples of a task, optionally one split. */
export function useTaskExamples(taskId: string | undefined, split?: string) {
  return useQuery({
    queryKey: ["tasks", taskId, "examples", split ?? "all"],
    enabled: Boolean(taskId),
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/tasks/{task_id}/examples", {
        params: { path: { task_id: taskId ?? "" }, query: split ? { split } : {} },
      });
      if (error) throw new Error("could not load examples");
      return data;
    },
  });
}

/** Blueprint Mode: create a task from the questionnaire. */
export function useCreateFromBlueprint() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: BlueprintIn) => {
      const { data, error } = await api.POST("/api/v1/tasks/blueprint", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** Add examples as JSON. */
export function useAddExamples(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (examples: ExampleIn[]) => {
      const { data, error } = await api.POST("/api/v1/tasks/{task_id}/examples", {
        params: { path: { task_id: taskId } },
        body: examples,
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** Upload a .json / .jsonl / .csv file of examples. */
export function useUploadExamples(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const { data, error } = await api.POST("/api/v1/tasks/{task_id}/examples/upload", {
        params: { path: { task_id: taskId } },
        body: form as unknown as { file: string },
        bodySerializer: (body) => body as unknown as FormData,
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** Soft-delete one example. */
export function useDeleteExample(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (exampleId: string) => {
      const { error } = await api.DELETE("/api/v1/tasks/{task_id}/examples/{example_id}", {
        params: { path: { task_id: taskId, example_id: exampleId } },
      });
      if (error) throw new Error("delete failed");
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** Delete a task and everything attached to it. */
export function useDeleteTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: string) => {
      const { error } = await api.DELETE("/api/v1/tasks/{task_id}", {
        params: { path: { task_id: taskId } },
      });
      if (error) throw new Error("delete failed");
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** Turn an API error body into a readable sentence. */
export function describeError(error: unknown): string {
  if (error && typeof error === "object") {
    const e = error as { message?: string; detail?: unknown };
    if (typeof e.message === "string") return e.message;
    if (Array.isArray(e.detail)) {
      return e.detail
        .map((d: { msg?: string; loc?: unknown[] }) => `${(d.loc ?? []).join(".")}: ${d.msg ?? ""}`)
        .join("; ");
    }
  }
  return "request failed";
}
