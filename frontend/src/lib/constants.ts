/**
 * constants.ts: names shared by several pages so they are spelled the same everywhere.
 * Serves: all modules. Connects: imported by pages and components; no logic here.
 */

/** The three dispatcher routes (M6), in the order the dashboard charts show them. */
export const ROUTES = ["specialist", "generalist", "cloud"] as const;
export type Route = (typeof ROUTES)[number];

/** The three ML backends (plan section 3). */
export const BACKENDS = ["mlx", "torch", "mock"] as const;
export type Backend = (typeof BACKENDS)[number];

/** Base URL users point their own apps at for Understudy capture (M2). */
export const PROXY_HINT = "http://localhost:8000/proxy/v1";
