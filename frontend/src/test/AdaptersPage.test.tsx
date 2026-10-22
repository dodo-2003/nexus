/**
 * AdaptersPage.test.tsx: the Adapters page lists adapters and shows the runtime swap latency.
 * Serves: M5. Connects: renders src/pages/adapters/AdaptersPage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdaptersPage } from "@/pages/adapters/AdaptersPage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

afterEach(() => vi.restoreAllMocks());

describe("AdaptersPage", () => {
  it("lists adapters and the runtime panel", async () => {
    mockApi({
      "GET /api/v1/adapters": [
        {
          id: "a1",
          task_id: "t1",
          name: "support-ticket-classifier",
          version: 2,
          base_model: "mock-tiny",
          backend: "mock",
          path: "/data/adapters/x",
          size_bytes: 2048,
          recipe: {},
          eval_summary: { accuracy: 0.9 },
          is_active: true,
          training_run_id: null,
          created_at: "2026-10-22T10:00:00Z",
        },
      ],
      "GET /api/v1/runtime": {
        backend: "mock",
        model_id: "mock-tiny",
        model_loaded: true,
        load_time_ms: 0.2,
        loaded_adapter_id: "a1",
        last_swap_ms: 1.5,
        swap_p50_ms: 1.2,
        swap_count: 3,
        memory_mb: 0,
        warm_adapters: ["a1"],
        cache_size: 4,
      },
    });
    renderWithProviders(<AdaptersPage />);
    expect(await screen.findByText(/support-ticket-classifier/)).toBeInTheDocument();
    expect(screen.getByText("active")).toBeInTheDocument();
    expect(screen.getByText("accuracy: 0.9")).toBeInTheDocument();
    expect(await screen.findByText("2 ms")).toBeInTheDocument();
  });
});
