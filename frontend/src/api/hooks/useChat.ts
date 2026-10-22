/**
 * useChat.ts: hooks for the Playground (M6 + M7): send a chat request, preview a route,
 * read the request log and the dispatch settings.
 * Serves: M6, M7. Connects: POST /v1/chat/completions (non-streaming; the x_nexus block
 * carries route, confidence, redactions, latency, cost), POST /api/v1/dispatch/preview,
 * GET /api/v1/requests, GET/PATCH /api/v1/dispatch/settings, POST /api/v1/privacy/redact.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../client";
import type { components } from "../schema";
import { describeError } from "./useTasks";

export type ChatCompletionIn = components["schemas"]["ChatCompletionIn"];
export type ChatCompletionOut = components["schemas"]["ChatCompletionOut"];
export type XNexus = components["schemas"]["XNexus"];
export type DispatchPreview = components["schemas"]["DispatchPreviewOut"];
export type DispatchSettings = components["schemas"]["DispatchSettingsOut"];
export type DispatchSettingsPatch = components["schemas"]["DispatchSettingsPatch"];
export type RequestLogRow = components["schemas"]["RequestLogOut"];
export type RedactOut = components["schemas"]["RedactOut"];

/** Send one chat request (non-streaming) and get the OpenAI-shaped answer with x_nexus. */
export function useChat() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: ChatCompletionIn) => {
      const { data, error } = await api.POST("/v1/chat/completions", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["requests"] });
      void queryClient.invalidateQueries({ queryKey: ["dispatch", "settings"] });
      void queryClient.invalidateQueries({ queryKey: ["runtime"] });
    },
  });
}

/** Where would this text go? */
export function useDispatchPreview() {
  return useMutation({
    mutationFn: async (body: { text: string; model: string; hard_local: boolean | null }) => {
      const { data, error } = await api.POST("/api/v1/dispatch/preview", { body });
      if (error) throw new Error(describeError(error));
      return data;
    },
  });
}

/** What the cloud would see for a text (placeholders), and the sensitivity score. */
export function useRedactPreview() {
  return useMutation({
    mutationFn: async (text: string) => {
      const { data, error } = await api.POST("/api/v1/privacy/redact", { body: { text } });
      if (error) throw new Error(describeError(error));
      return data;
    },
  });
}

/** The dispatch log, newest first. */
export function useRequests(size = 20) {
  return useQuery({
    queryKey: ["requests", size],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/requests", {
        params: { query: { page: 1, size } },
      });
      if (error) throw new Error("could not load the request log");
      return data;
    },
    refetchInterval: 10_000,
  });
}

/** The dispatcher's knobs plus today's budget use. */
export function useDispatchSettings() {
  return useQuery({
    queryKey: ["dispatch", "settings"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/dispatch/settings");
      if (error) throw new Error("could not load dispatch settings");
      return data;
    },
  });
}

/** PATCH the dispatcher's knobs. */
export function useUpdateDispatchSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (patch: DispatchSettingsPatch) => {
      const { data, error } = await api.PATCH("/api/v1/dispatch/settings", { body: patch });
      if (error) throw new Error(describeError(error));
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(["dispatch", "settings"], data);
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });
}

/** Selectable models: auto, generalist, every active adapter. */
export function useChatModels() {
  return useQuery({
    queryKey: ["chat", "models"],
    queryFn: async () => {
      const { data, error } = await api.GET("/v1/models");
      if (error) throw new Error("could not load models");
      return data.data;
    },
  });
}
