/**
 * TasksPage.test.tsx: the Tasks page lists tasks with split counts.
 * Serves: M2. Connects: renders src/pages/tasks/TasksPage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TasksPage } from "@/pages/tasks/TasksPage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

afterEach(() => vi.restoreAllMocks());

describe("TasksPage", () => {
  it("lists tasks with counts", async () => {
    mockApi({
      "GET /api/v1/tasks": [
        {
          id: "t1",
          name: "Support ticket classifier",
          slug: "support-ticket-classifier",
          description: "",
          task_type: "classify",
          input_schema: {},
          output_schema: { labels: ["a", "b"] },
          intake_mode: "blueprint",
          spec: {},
          status: "ready",
          counts: { train: 6, valid: 0, held_out: 2 },
          created_at: "2026-10-22T10:00:00Z",
          updated_at: "2026-10-22T10:00:00Z",
        },
      ],
    });
    renderWithProviders(<TasksPage />);
    expect(await screen.findByText("Support ticket classifier")).toBeInTheDocument();
    expect(screen.getByText("6 / 0 / 2")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New task" })).toBeInTheDocument();
  });
});
