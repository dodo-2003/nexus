/**
 * format.ts: tiny formatting helpers (bytes, milliseconds, USD, percentages).
 * Serves: all pages that show numbers (Dashboard, Adapters, Training, Playground).
 * Connects: pure functions, no imports; unit-tested in src/test/format.test.ts.
 */

/** 1536 -> "1.5 KB", 0 -> "0 B". */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "–";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value < 10 && i > 0 ? value.toFixed(1) : Math.round(value)} ${units[i]}`;
}

/** 1234 -> "1.23 s", 42 -> "42 ms". */
export function formatMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "–";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

/** 0.001234 -> "$0.0012"; larger values get two decimals. */
export function formatUsd(usd: number): string {
  if (!Number.isFinite(usd)) return "–";
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
}

/** 0.873 -> "87%". */
export function formatPercent(fraction: number): string {
  if (!Number.isFinite(fraction)) return "–";
  return `${Math.round(fraction * 100)}%`;
}
