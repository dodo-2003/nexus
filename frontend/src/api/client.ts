/**
 * client.ts: the one typed HTTP client the frontend uses to talk to the NEXUS API.
 * Serves: all modules. Connects: `paths` comes from the generated src/api/schema.d.ts
 * (run `make types` after changing the backend); hooks in src/api/hooks/ call `api.GET(...)`.
 * Base URL: empty means "the same server": the Vite proxy forwards to localhost:8000 in dev,
 * and on the Hugging Face Space the API serves this app itself. Set VITE_API_URL only when
 * the API lives elsewhere (the paid Fly.io setup). The demo API key is sent as X-API-Key.
 */
import createClient from "openapi-fetch";

import type { paths } from "./schema";

export const API_BASE_URL: string = import.meta.env.VITE_API_URL ?? "";

const API_KEY_STORAGE = "nexus.apiKey";

/** Read the demo API key the user entered on the Settings page (null when unset). */
export function getApiKey(): string | null {
  try {
    return localStorage.getItem(API_KEY_STORAGE);
  } catch {
    return null;
  }
}

/** Store (or clear, with null) the demo API key. */
export function setApiKey(key: string | null): void {
  try {
    if (key) localStorage.setItem(API_KEY_STORAGE, key);
    else localStorage.removeItem(API_KEY_STORAGE);
  } catch {
    // localStorage can be unavailable (private mode); the key is then session-only.
  }
}

export const api = createClient<paths>({
  baseUrl: API_BASE_URL,
  // Late-bound so tests can stub globalThis.fetch after this module has loaded.
  fetch: (input: Request | URL | string, init?: RequestInit) => globalThis.fetch(input, init),
});

// Attach the API key to every request. The backend ignores it when auth is off.
api.use({
  onRequest({ request }) {
    const key = getApiKey();
    if (key) request.headers.set("X-API-Key", key);
    return request;
  },
});

/** Build an absolute URL for endpoints that bypass openapi-fetch (SSE, downloads). */
export function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`;
}
