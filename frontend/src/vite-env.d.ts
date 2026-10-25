/**
 * vite-env.d.ts: types for `import.meta.env` so VITE_* variables are checked by TypeScript.
 * Serves: the whole frontend. Connects: read by src/api/client.ts and pages.
 */
/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Absolute API origin when the API is on another host (e.g. Fly.io); empty = same server. */
  readonly VITE_API_URL?: string;
  /** "true" on the cloud demo: the Settings page asks for the demo API key. */
  readonly VITE_DEMO_MODE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
