/**
 * format.test.ts: unit tests for the number formatters in src/lib/format.ts.
 * Serves: all pages that show numbers. Connects: pure function tests, no DOM.
 */
import { describe, expect, it } from "vitest";

import { formatBytes, formatMs, formatPercent, formatUsd } from "@/lib/format";

describe("format helpers", () => {
  it("formats bytes with a sensible unit", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(50 * 1024 * 1024)).toBe("50 MB");
  });
  it("formats milliseconds and seconds", () => {
    expect(formatMs(42)).toBe("42 ms");
    expect(formatMs(1234)).toBe("1.23 s");
  });
  it("formats dollars and percentages", () => {
    expect(formatUsd(0.001234)).toBe("$0.0012");
    expect(formatUsd(12.5)).toBe("$12.50");
    expect(formatPercent(0.873)).toBe("87%");
  });
});
