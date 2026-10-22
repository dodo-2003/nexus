/**
 * main.tsx: the React entry point. Creates the TanStack Query client and the router,
 * then mounts <App /> into #root (see index.html).
 * Serves: the whole web UI. Connects: routes come from src/routes.tsx; data fetching
 * everywhere goes through the QueryClient created here.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "react-router-dom";

import "./index.css";
import { router } from "./routes";

/** One QueryClient for the app. Short stale time: local API, cheap to refetch. */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 5_000, retry: 1, refetchOnWindowFocus: false },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
