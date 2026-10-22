/**
 * RouteChip.tsx: the colour-coded route of a reply: specialist / generalist / cloud (M6).
 * Serves: M6. Connects: Playground replies and the request log table.
 */
import { Badge } from "@/components/ui/badge";

import type { Route } from "@/lib/constants";

interface RouteChipProps {
  route: Route;
  adapter?: string | null;
}

const STYLES: Record<Route, string> = {
  specialist: "bg-emerald-600 text-white",
  generalist: "bg-sky-600 text-white",
  cloud: "bg-violet-600 text-white",
};

/** Route badge, with the adapter name for specialists. */
export function RouteChip({ route, adapter }: RouteChipProps) {
  return (
    <Badge className={STYLES[route]} title={adapter ?? undefined}>
      {route}
      {route === "specialist" && adapter ? ` · ${adapter}` : ""}
    </Badge>
  );
}
