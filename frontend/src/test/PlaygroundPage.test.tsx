/**
 * PlaygroundPage.test.tsx: sending a message renders the reply with its route chip.
 * Serves: M6, M7. Connects: renders src/pages/playground/PlaygroundPage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PlaygroundPage } from "@/pages/playground/PlaygroundPage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

afterEach(() => vi.restoreAllMocks());

describe("PlaygroundPage", () => {
  it("sends a message and shows the route and redaction diff", async () => {
    mockApi({
      "GET /v1/models": {
        object: "list",
        data: [{ id: "auto", object: "model", created: 1, owned_by: "nexus", nexus_kind: "auto" }],
      },
      "GET /api/v1/dispatch/settings": {
        hard_local: false,
        escalation_budget_per_day: 50,
        task_match_threshold: 0.35,
        confidence_threshold: -1,
        confidence_signal: "mean_logprob",
        sensitivity_threshold: 6,
        cloud_provider: "mock",
        cloud_model: "m",
        budget_used_today: 1,
        classifier_tasks: 1,
        classifier_examples: 10,
      },
      "GET /api/v1/requests": { items: [], total: 0, page: 1, size: 15 },
      "POST /v1/chat/completions": {
        id: "c1",
        object: "chat.completion",
        created: 1,
        model: "auto",
        choices: [
          {
            index: 0,
            message: { role: "assistant", content: "Cloud answer for sam@example.com" },
            finish_reason: "stop",
          },
        ],
        usage: { prompt_tokens: 5, completion_tokens: 4, total_tokens: 9 },
        x_nexus: {
          route: "cloud",
          task: "support",
          adapter: null,
          task_match_score: 0.9,
          confidence: -2.1,
          escalated: true,
          escalation_refused: false,
          refusal_reason: null,
          redactions: 1,
          redacted_preview: "mail <EMAIL_1>",
          latency_ms: 12,
          swap_ms: 0,
          cost_usd: 0.0001,
          backend: "cloud",
          model: "mock-cloud",
        },
      },
    });
    renderWithProviders(<PlaygroundPage />);
    await userEvent.type(await screen.findByLabelText("Message"), "mail sam@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Cloud answer for sam@example.com")).toBeInTheDocument();
    expect(screen.getByText("cloud")).toBeInTheDocument();
    expect(screen.getByText("<EMAIL_1>")).toBeInTheDocument();
    expect(screen.getByText("unsure")).toBeInTheDocument();
  });
});
