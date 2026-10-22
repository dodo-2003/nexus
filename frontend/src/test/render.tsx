/**
 * render.tsx: test helper that renders a component inside the providers the app uses
 * (TanStack Query + a memory router), so page tests look like real usage.
 * Serves: frontend tests. Connects: wraps @testing-library/react's render.
 */
import type { ReactElement } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

/** Render `ui` with a fresh QueryClient (retries off) and a memory router at `route`. */
export function renderWithProviders(ui: ReactElement, route = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}
