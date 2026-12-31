/**
 * HealthReportView.test.tsx: the dataset health report shows the endpoint teacher's host and usage.
 * Serves: M3. Connects: renders src/pages/datasets/HealthReportView.tsx with a static report.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { HealthReportView } from "@/pages/datasets/HealthReportView";

const usage = {
  calls: 3,
  attempts: 4,
  requested_blocks: 24,
  parsed_blocks: 23,
  tokens_in: 300,
  tokens_out: 120,
};

describe("HealthReportView", () => {
  it("shows the endpoint teacher, its usage and what was sent", () => {
    render(
      <HealthReportView
        report={{
          generated: 23,
          kept: 20,
          teacher: "endpoint",
          backend: "endpoint",
          teacher_model: "mlx-community/Qwen2.5-7B-Instruct-4bit",
          teacher_model_served: "qwen-served",
          teacher_host: "http://100.101.102.103:8080",
          teacher_off_machine: true,
          teacher_usage: usage,
          teacher_privacy: { seeds_sent: 8, seed_entities_redacted: 1 },
        }}
      />,
    );
    expect(
      screen.getByText("qwen-served at http://100.101.102.103:8080 (off this machine)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("3 calls (4 attempts) · 23 of 24 blocks parsed · 300 tokens in, 120 out"),
    ).toBeInTheDocument();
    expect(screen.getByText("8, 1 entities redacted")).toBeInTheDocument();
  });

  it("leaves the endpoint rows out for a local run", () => {
    render(
      <HealthReportView
        report={{
          teacher: "local",
          backend: "mock",
          teacher_host: null,
          teacher_usage: { ...usage, tokens_in: 0, tokens_out: 0 },
        }}
      />,
    );
    expect(screen.queryByText("Teacher endpoint")).toBeNull();
    expect(screen.queryByText("Seeds sent")).toBeNull();
    expect(screen.getByText("Teacher usage")).toBeInTheDocument();
  });
});
