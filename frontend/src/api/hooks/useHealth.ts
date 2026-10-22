/**
 * useHealth.ts: polls GET /api/v1/health (version, backend, model, demo mode).
 * Serves: M1 (backend selection is reported here) and the app shell.
 * Connects: BackendBadge and DemoBanner render from this; the Hardware page reuses it.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "../client";

/** Health query, refreshed every 10 s so the badge notices restarts and backend changes. */
export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/health");
      if (error) throw new Error("health request failed");
      return data;
    },
    refetchInterval: 10_000,
  });
}
