/**
 * HardwarePage.test.tsx: the Hardware page shows the tier and the recommended model.
 * Serves: M1. Connects: renders src/pages/hardware/HardwarePage.tsx against mocked fetch.
 */
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HardwarePage } from "@/pages/hardware/HardwarePage";
import { mockApi } from "./mockApi";
import { renderWithProviders } from "./render";

const feasibility = {
  model_id: "qwen2.5-3b-4bit",
  backend: "mlx",
  fits: "fits",
  predicted_peak_gb: 4.1,
  resident_gb: 2.0,
  budget_gb: 80,
  breakdown_gb: { weights: 1.5, lora_state: 0.1, activations: 1.2, overhead: 0.5 },
  predicted_minutes: 3.5,
  reasons: [],
  config: {
    rank: 8,
    alpha: 16,
    seq_len: 1024,
    batch_size: 4,
    iters: 100,
    num_layers: 16,
    learning_rate: 0.0001,
    precision: "4bit-qlora",
  },
};

afterEach(() => vi.restoreAllMocks());

describe("HardwarePage", () => {
  it("shows the tier, the chip and the recommended model", async () => {
    mockApi({
      "GET /api/v1/hardware/profile": {
        id: "p1",
        created_at: "2026-10-22T10:00:00Z",
        platform: "darwin",
        os_version: "27.0",
        chip: "Apple M3 Max",
        cpu_cores: 16,
        total_memory_gb: 128,
        available_memory_gb: 90,
        gpu: "apple-unified",
        gpu_memory_gb: 128,
        free_disk_gb: 5000,
        tier: "bench",
        backend_selected: "mock",
        backend_ideal: "mlx",
        backends_available: { mlx: false, torch: false, mock: true },
        recommended_config: {
          backend: "mlx",
          tier: "bench",
          model_id: "qwen2.5-3b-4bit",
          feasibility,
          candidates: [],
          formula: "",
        },
      },
      "GET /api/v1/hardware/models": [],
    });
    renderWithProviders(<HardwarePage />);
    expect(await screen.findByText("Apple M3 Max")).toBeInTheDocument();
    expect(screen.getByText("bench")).toBeInTheDocument();
    expect(screen.getByText("qwen2.5-3b-4bit")).toBeInTheDocument();
    expect(screen.getByText("fits")).toBeInTheDocument();
  });
});
