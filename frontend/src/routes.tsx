/**
 * routes.tsx: one entry per page. Add a page here and a link in App.tsx's NAV list.
 * Serves: all modules (each page maps to one). Connects: main.tsx hands this router to
 * <RouterProvider>; App.tsx is the layout shell that renders the matched page in <Outlet />.
 */
import { createBrowserRouter } from "react-router-dom";

import { App } from "./App";
import { AdaptersPage } from "./pages/adapters/AdaptersPage";
import { DashboardPage } from "./pages/dashboard/DashboardPage";
import { DatasetsPage } from "./pages/datasets/DatasetsPage";
import { HardwarePage } from "./pages/hardware/HardwarePage";
import { PlaygroundPage } from "./pages/playground/PlaygroundPage";
import { SandboxPage } from "./pages/sandbox/SandboxPage";
import { SettingsPage } from "./pages/settings/SettingsPage";
import { TaskDetailPage } from "./pages/tasks/TaskDetailPage";
import { TasksPage } from "./pages/tasks/TasksPage";
import { TaskWizardPage } from "./pages/tasks/TaskWizardPage";
import { TrainingPage } from "./pages/training/TrainingPage";
import { TrainingRunPage } from "./pages/training/TrainingRunPage";
import { UnderstudyPage } from "./pages/understudy/UnderstudyPage";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <App />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "hardware", element: <HardwarePage /> },
      { path: "tasks", element: <TasksPage /> },
      { path: "tasks/new", element: <TaskWizardPage /> },
      { path: "tasks/:id", element: <TaskDetailPage /> },
      { path: "datasets", element: <DatasetsPage /> },
      { path: "training", element: <TrainingPage /> },
      { path: "training/:id", element: <TrainingRunPage /> },
      { path: "adapters", element: <AdaptersPage /> },
      { path: "playground", element: <PlaygroundPage /> },
      { path: "understudy", element: <UnderstudyPage /> },
      { path: "sandbox", element: <SandboxPage /> },
      { path: "settings", element: <SettingsPage /> },
    ],
  },
]);
