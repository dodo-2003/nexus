/**
 * vite.config.ts: build, dev-server and test configuration for the NEXUS web UI.
 * Serves: the whole frontend (every proposal module has a page here).
 * Connects: `npm run dev` proxies `/api`, `/v1` and `/proxy` to the FastAPI server on :8000
 * so the browser never fights CORS locally; `vitest` reads the `test` block below.
 */
import path from "node:path";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const API_TARGET = process.env.VITE_DEV_API_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: API_TARGET, changeOrigin: true },
      "/v1": { target: API_TARGET, changeOrigin: true },
      "/proxy": { target: API_TARGET, changeOrigin: true },
      "/openapi.json": { target: API_TARGET, changeOrigin: true },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    // jsdom has no document base URL for fetch; an absolute API origin keeps the mocks simple.
    env: { VITE_API_URL: "http://localhost" },
  },
});
