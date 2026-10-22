/**
 * useRuntime.ts: hooks for the M5 runtime panel (resident base, swaps, cache) and model load.
 * Serves: M5. Connects: GET /api/v1/runtime, POST /api/v1/runtime/load.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";

export type RuntimeStatus = components["schemas"]["RuntimeOut"];

/** Runtime status, refreshed every 5 s so swap numbers stay live. */
export function useRuntime() {
  return useQuery({
    queryKey: ["runtime"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/runtime");
      if (error) throw new Error("could not load runtime status");
      return data;
    },
    refetchInterval: 5_000,
  });
}

/** Switch the resident base model. */
export function useLoadModel() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (modelId: string) => {
      const { data, error } = await api.POST("/api/v1/runtime/load", {
        body: { model_id: modelId },
      });
      if (error) throw new Error("model load failed");
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["runtime"] });
      void queryClient.invalidateQueries({ queryKey: ["health"] });
    },
  });
}
