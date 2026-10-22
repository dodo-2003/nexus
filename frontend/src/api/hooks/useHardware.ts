/**
 * useHardware.ts: hooks for M1 Hardware Autopilot (profile, catalogue, fit checker).
 * Serves: M1. Connects: GET /api/v1/hardware/profile, GET /api/v1/hardware/models,
 * POST /api/v1/hardware/recommend; used by the Hardware and Settings pages.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";

export type HardwareProfile = components["schemas"]["HardwareProfileOut"];
export type CatalogModel = components["schemas"]["CatalogModelOut"];
export type RecommendIn = components["schemas"]["RecommendIn"];
export type Recommendation = components["schemas"]["RecommendationOut"];
export type Feasibility = components["schemas"]["FeasibilityOut"];

/** The machine profile with M1's recommendation. */
export function useHardwareProfile() {
  return useQuery({
    queryKey: ["hardware", "profile"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/hardware/profile");
      if (error) throw new Error("could not load the hardware profile");
      return data;
    },
  });
}

/** The model catalogue with this machine's fit verdicts. */
export function useCatalogModels() {
  return useQuery({
    queryKey: ["hardware", "models"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/hardware/models");
      if (error) throw new Error("could not load the model catalogue");
      return data;
    },
  });
}

/** "Will model X fit?" with optional what-if overrides. */
export function useRecommend() {
  return useMutation({
    mutationFn: async (body: RecommendIn) => {
      const { data, error } = await api.POST("/api/v1/hardware/recommend", { body });
      if (error) throw new Error("recommendation failed");
      return data;
    },
  });
}
