/**
 * setup.ts: vitest setup. Adds the jest-dom matchers (toBeInTheDocument, ...).
 * Serves: frontend tests. Connects: listed in vite.config.ts `test.setupFiles`.
 */
import "@testing-library/jest-dom/vitest";
