/**
 * useUnderstudy.ts: Understudy Mode (M2): capture settings and captured traffic.
 * Serves: M2. Connects: /api/v1/understudy/*.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type UnderstudySettings = components["schemas"]["UnderstudySettingsOut"];
export type Capture = components["schemas"]["CaptureOut"];

/** Capture on/off, upstream, proxy URL, count. */
export function useUnderstudySettings() {
  return useQuery({
    queryKey: ["understudy", "settings"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/understudy/settings");
      if (error) throw new Error("could not load understudy settings");
      return data;
    },
    refetchInterval: 10_000,
  });
}

/** PATCH capture settings. */
export function useUpdateUnderstudy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (patch: components["schemas"]["UnderstudySettingsPatch"]) => {
      const { data, error } = await api.PATCH("/api/v1/understudy/settings", { body: patch });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["understudy", "settings"], data);
      void queryClient.invalidateQueries({ queryKey: ["health"] });
    },
  });
}

/** Captured traffic, newest first. */
export function useCaptures() {
  return useQuery({
    queryKey: ["understudy", "captures"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/understudy/captures", {
        params: { query: { limit: 100, offset: 0 } },
      });
      if (error) throw new Error("could not load captures");
      return data;
    },
    refetchInterval: 10_000,
  });
}

/** Redact, delete, promote. */
export function useCaptureActions() {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["understudy"] });
    void queryClient.invalidateQueries({ queryKey: ["tasks"] });
  };
  const redact = useMutation({
    mutationFn: async (id: string) => {
      const { data, error } = await api.POST("/api/v1/understudy/captures/{capture_id}/redact", {
        params: { path: { capture_id: id } },
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: async (id: string) => {
      const { error } = await api.DELETE("/api/v1/understudy/captures/{capture_id}", {
        params: { path: { capture_id: id } },
      });
      if (error) throw new Error(describeError(error));
    },
    onSuccess: refresh,
  });
  const promote = useMutation({
    mutationFn: async (body: components["schemas"]["PromoteIn"]) => {
      const { data, error } = await api.POST("/api/v1/understudy/captures/promote", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: refresh,
  });
  return { redact, remove, promote };
}
