/**
 * useAdapters.ts: hooks for M5 Adapter Registry (list, activate, delete, import, benchmark).
 * Serves: M5. Connects: /api/v1/adapters/*; used by the Adapters page. Export is a plain
 * download link built with `adapterExportUrl`.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, apiUrl } from "../client";
import type { components } from "../schema";

export type Adapter = components["schemas"]["AdapterOut"];
export type SwapBenchmark = components["schemas"]["SwapBenchmarkOut"];

/** All registered adapters, newest first. */
export function useAdapters() {
  return useQuery({
    queryKey: ["adapters"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/adapters");
      if (error) throw new Error("could not load adapters");
      return data;
    },
  });
}

/** Make an adapter the active specialist for its task. */
export function useActivateAdapter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (adapterId: string) => {
      const { data, error } = await api.POST("/api/v1/adapters/{adapter_id}/activate", {
        params: { path: { adapter_id: adapterId } },
      });
      if (error) throw new Error("activate failed");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["adapters"] });
      void queryClient.invalidateQueries({ queryKey: ["runtime"] });
    },
  });
}

/** Delete an adapter and its files. */
export function useDeleteAdapter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (adapterId: string) => {
      const { error } = await api.DELETE("/api/v1/adapters/{adapter_id}", {
        params: { path: { adapter_id: adapterId } },
      });
      if (error) throw new Error("delete failed");
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["adapters"] });
      void queryClient.invalidateQueries({ queryKey: ["runtime"] });
    },
  });
}

/** Swap an adapter in and out a few times and report cold / warm latency. */
export function useBenchmarkSwap() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (adapterId: string) => {
      const { data, error } = await api.POST("/api/v1/adapters/{adapter_id}/benchmark-swap", {
        params: { path: { adapter_id: adapterId }, query: { rounds: 5 } },
      });
      if (error) throw new Error("benchmark failed");
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["runtime"] }),
  });
}

/** Upload an exported zip. openapi-fetch needs a FormData body for multipart uploads. */
export function useImportAdapter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const { data, error } = await api.POST("/api/v1/adapters/import", {
        // The generated type wants the field names; the browser sets the multipart boundary.
        body: form as unknown as { file: string; task_id?: string | null },
        bodySerializer: (body) => body as unknown as FormData,
      });
      if (error) throw new Error("import failed");
      return data;
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["adapters"] }),
  });
}

/** Download URL for an adapter's zip export. */
export function adapterExportUrl(adapterId: string): string {
  return apiUrl(`/api/v1/adapters/${adapterId}/export`);
}
