/**
 * useSettings.ts: hooks for the settings endpoints (read, partial update).
 * Serves: all modules (Settings page). Connects: GET/PATCH /api/v1/settings.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";

export type Settings = components["schemas"]["SettingsOut"];
export type SettingsPatch = components["schemas"]["SettingsPatch"];

/** All settings, secrets masked. */
export function useSettings() {
  return useQuery({
    queryKey: ["settings"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/settings");
      if (error) throw new Error("could not load settings");
      return data;
    },
  });
}

/** PATCH any subset of settings. */
export function useUpdateSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (patch: SettingsPatch) => {
      const { data, error } = await api.PATCH("/api/v1/settings", { body: patch });
      if (error) throw new Error("settings update failed");
      return data;
    },
    onSuccess: (data) => queryClient.setQueryData(["settings"], data),
  });
}
