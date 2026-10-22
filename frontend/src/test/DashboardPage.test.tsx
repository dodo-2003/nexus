/**
 * DashboardPage.test.tsx: the Dashboard shows the cards and names a losing adapter honestly.
 * Serves: M8. Connects: renders src/pages/dashboard/DashboardPage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "@/pages/dashboard/DashboardPage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

afterEach(() => vi.restoreAllMocks());

describe("DashboardPage", () => {
  it("renders the cards and the honest losses line", async () => {
    const point = {
      task: "support",
      task_id: "t",
      metric: "accuracy",
      base: 0.5,
      adapter: 0.25,
      cloud: null,
      delta: -0.25,
      n: 4,
    };
    mockApi({
      "GET /api/v1/dashboard/summary": {
        backend: "mock",
        model: "mock-tiny",
        demo_mode: false,
        startup_warnings: [],
        requests_total: 10,
        requests_local: 9,
        local_share: 0.9,
        requests_by_route: { specialist: 7, generalist: 2, cloud: 1 },
        seeded_requests: 0,
        cloud_spend_usd: 0.01,
        cloud_spend_avoided_usd: 0.09,
        cost_per_1k_local_usd: 0.001,
        cost_per_1k_cloud_usd: 1.2,
        active_adapters: 1,
        latest_eval: point,
        quality_by_task: [point],
        honest_losses: [point],
        route_share_over_time: [{ day: "2026-10-22", specialist: 7, generalist: 2, cloud: 1 }],
        dispatch_precision: {
          accuracy: 0.8,
          macro_precision: 0.75,
          macro_recall: 0.7,
          n_examples: 12,
        },
        privacy: { escalated: 1, redactions_total: 2, leakage_rate: 0, escalation_refused: 0 },
      },
    });
    renderWithProviders(<DashboardPage />);
    expect(await screen.findByText("90%")).toBeInTheDocument();
    expect(screen.getByText("-25 pts")).toBeInTheDocument();
    expect(screen.getByText(/The adapter lost on: support/)).toBeInTheDocument();
    expect(screen.getByText("80%")).toBeInTheDocument();
  });
});
