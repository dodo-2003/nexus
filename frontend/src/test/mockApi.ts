/**
 * mockApi.ts: stub `fetch` for page tests with canned JSON per "METHOD /path".
 * Serves: frontend tests. Connects: pages call the real hooks; only the network is faked.
 */
import { vi } from "vitest";

type Routes = Record<string, unknown>;

/** Install a fetch mock; unknown routes return 404 so a missing stub fails loudly. */
export function mockApi(routes: Routes) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const path = new URL(url, "http://localhost").pathname;
    const method = (
      init?.method ?? (input instanceof Request ? input.method : "GET")
    ).toUpperCase();
    const key = `${method} ${path}`;
    if (!(key in routes)) {
      return new Response(JSON.stringify({ code: "not_found", message: key }), {
        status: 404,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(JSON.stringify(routes[key]), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
}
