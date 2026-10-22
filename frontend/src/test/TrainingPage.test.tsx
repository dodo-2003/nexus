/**
 * TrainingPage.test.tsx: the Training page lists runs with their precision label.
 * Serves: M4. Connects: renders src/pages/training/TrainingPage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TrainingPage } from "@/pages/training/TrainingPage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

afterEach(() => vi.restoreAllMocks());

describe("TrainingPage", () => {
  it("lists runs with backend and precision", async () => {
    mockApi({
      "GET /api/v1/health": {
        status: "ok",
        version: "0.1.0",
        backend: "mock",
        model_loaded: "mock-tiny",
        backends_available: { mock: true },
        db_path: "",
        demo_mode: false,
      },
      "GET /api/v1/tasks": [],
      "GET /api/v1/datasets": [],
      "GET /api/v1/hardware/models": [],
      "GET /api/v1/training/runs": [
        {
          id: "run12345678",
          task_id: "t",
          dataset_id: "d",
          backend: "torch",
          base_model: "smollm2-135m",
          precision: "fp32-lora",
          config: { iters: 30 },
          status: "succeeded",
          started_at: null,
          finished_at: null,
          metrics: { steps_completed: 30, final_train_loss: 1.2346, duration_s: 61 },
          log_path: null,
          adapter_id: "a",
          job_id: "j",
          error: null,
          created_at: "2026-10-22T10:00:00Z",
        },
      ],
    });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText("fp32-lora")).toBeInTheDocument();
    expect(screen.getByText("1.235")).toBeInTheDocument();
    expect(screen.getByText("30 / 30")).toBeInTheDocument();
  });
});
