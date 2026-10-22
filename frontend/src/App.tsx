/**
 * App.tsx: the layout shell: sidebar navigation, the backend badge and the page outlet.
 * Serves: all modules (navigation to every page). Connects: routes.tsx renders this at "/"
 * and puts the matched page in <Outlet />; BackendBadge reads /api/v1/health.
 */
import {
  Activity,
  BookOpenCheck,
  Boxes,
  Cpu,
  Database,
  FlaskConical,
  LayoutDashboard,
  ListChecks,
  MessageSquare,
  Settings,
  ShieldCheck,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { cn } from "cn";

import { BackendBadge } from "./components/shared/BackendBadge";
import { DemoBanner } from "./components/shared/DemoBanner";

interface NavItem {
  to: string;
  label: string;
  module: string;
  icon: LucideIcon;
}

/** Sidebar entries, in the order a newcomer should explore them. */
const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", module: "M8", icon: LayoutDashboard },
  { to: "/hardware", label: "Hardware", module: "M1", icon: Cpu },
  { to: "/tasks", label: "Tasks", module: "M2", icon: ListChecks },
  { to: "/datasets", label: "Datasets", module: "M3", icon: Database },
  { to: "/training", label: "Training", module: "M4", icon: Activity },
  { to: "/adapters", label: "Adapters", module: "M5", icon: Boxes },
  { to: "/playground", label: "Playground", module: "M6+M7", icon: MessageSquare },
  { to: "/understudy", label: "Understudy", module: "M2", icon: BookOpenCheck },
  { to: "/sandbox", label: "Sandbox & Policy", module: "M9", icon: ShieldCheck },
  { to: "/settings", label: "Settings", module: "all", icon: Settings },
];

/** The application frame: a fixed sidebar on the left and the current page on the right. */
export function App() {
  return (
    <div className="flex min-h-screen">
      <aside className="flex w-60 shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground">
        <div className="flex items-center gap-2 px-4 py-4">
          <FlaskConical className="size-5" aria-hidden />
          <span className="text-lg font-semibold tracking-tight">NEXUS</span>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 px-2">
          {NAV.map(({ to, label, module, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-sidebar-accent",
                  isActive && "bg-sidebar-accent font-medium",
                )
              }
            >
              <Icon className="size-4" aria-hidden />
              <span className="flex-1">{label}</span>
              <span className="text-xs text-muted-foreground">{module}</span>
            </NavLink>
          ))}
        </nav>
        <div className="border-t px-4 py-3">
          <BackendBadge />
        </div>
      </aside>
      <main className="flex min-w-0 flex-1 flex-col">
        <DemoBanner />
        <div className="flex-1 p-6">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
