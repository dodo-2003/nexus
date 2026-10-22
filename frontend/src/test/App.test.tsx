/**
 * App.test.tsx: the sidebar lists every page and the badge copes with an unreachable API.
 * Serves: the app shell. Connects: renders src/App.tsx with the test providers.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { renderWithProviders } from "./render";

describe("App shell", () => {
  it("shows a navigation link for every page", () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline"));
    renderWithProviders(<App />);
    for (const label of [
      "Dashboard",
      "Hardware",
      "Tasks",
      "Datasets",
      "Training",
      "Adapters",
      "Playground",
      "Understudy",
      "Sandbox & Policy",
      "Settings",
    ]) {
      expect(screen.getByRole("link", { name: new RegExp(label) })).toBeInTheDocument();
    }
  });
});
