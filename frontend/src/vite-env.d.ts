/**
 * vite-env.d.ts: types for `import.meta.env` so VITE_* variables are checked by TypeScript.
 * Serves: the whole frontend. Connects: read by src/api/client.ts and pages.
 */
/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Absolute API origin in production (e.g. https://nexus-api.fly.dev); empty in dev. */
  readonly VITE_API_URL?: string;
  /** "true" on the cloud demo: the Settings page asks for the demo API key. */
  readonly VITE_DEMO_MODE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
