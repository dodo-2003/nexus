/**
 * useSandbox.ts: M9 policies, sandbox execution and the audit log.
 * Serves: M9. Connects: /api/v1/policies, /api/v1/sandbox/execute, /api/v1/audit[/verify].
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type Policy = components["schemas"]["PolicyOut"];
export type AuditRow = components["schemas"]["AuditRowOut"];
export type ExecuteOut = components["schemas"]["ExecuteOut"];
export type AuditVerify = components["schemas"]["AuditVerifyOut"];

/** All policies. */
export function usePolicies() {
  return useQuery({
    queryKey: ["policies"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/policies");
      if (error) throw new Error("could not load policies");
      return data;
    },
  });
}

/** Activate a policy. */
export function useActivatePolicy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const { data, error } = await api.POST("/api/v1/policies/{policy_id}/activate", {
        params: { path: { policy_id: id } },
      });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["policies"] });
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    },
  });
}

/** Run code under the active policy. */
export function useExecute() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: { code: string; language: string; timeout_s: number }) => {
      const { data, error } = await api.POST("/api/v1/sandbox/execute", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: ["audit"] }),
  });
}

/** Audit rows, newest first. */
export function useAudit() {
  return useQuery({
    queryKey: ["audit", "rows"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/audit", {
        params: { query: { limit: 100, offset: 0 } },
      });
      if (error) throw new Error("could not load the audit log");
      return data;
    },
  });
}

/** Walk the chain. */
export function useVerifyAudit() {
  return useMutation({
    mutationFn: async () => {
      const { data, error } = await api.GET("/api/v1/audit/verify");
      if (error) throw new Error("verify failed");
      return data;
    },
  });
}
