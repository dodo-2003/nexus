/**
 * TasksPage.tsx: the "Tasks" page. Proposal module: M2 Dual-mode Data Acquisition.
 * Lists tasks with their example counts per split and links to the Blueprint wizard.
 * Connects: routed from src/routes.tsx; data via src/api/hooks/useTasks.ts only.
 */
import { Link } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { PageHeader } from "@/components/shared/PageHeader";

import { useDeleteTask, useTasks } from "@/api/hooks/useTasks";

/** The Tasks list. */
export function TasksPage() {
  const tasks = useTasks();
  const remove = useDeleteTask();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tasks"
        module="M2"
        description="A task is a thing you want a specialist for. Create one with the Blueprint questionnaire."
        actions={
          <Button asChild>
            <Link to="/tasks/new">New task</Link>
          </Button>
        }
      />
      <Card>
        <CardContent>
          {tasks.isPending ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
          {tasks.data && tasks.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No tasks yet. Start with{" "}
              <Link className="underline" to="/tasks/new">
                New task
              </Link>
              .
            </p>
          ) : null}
          {tasks.data && tasks.data.length > 0 ? (
            <table className="w-full text-sm">
              <thead className="text-left text-muted-foreground">
                <tr>
                  <th className="py-1">Task</th>
                  <th>Type</th>
                  <th>Examples (train / valid / held out)</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tasks.data.map((t) => (
                  <tr key={t.id} className="border-t">
                    <td className="py-2">
                      <Link
                        className="font-medium underline-offset-2 hover:underline"
                        to={`/tasks/${t.id}`}
                      >
                        {t.name}
                      </Link>
                      <div className="text-xs text-muted-foreground">{t.slug}</div>
                    </td>
                    <td>
                      <Badge variant="outline">{t.task_type}</Badge>
                    </td>
                    <td className="tabular-nums">
                      {t.counts.train} / {t.counts.valid} / {t.counts.held_out}
                    </td>
                    <td>
                      <Badge variant="secondary">{t.status}</Badge>
                    </td>
                    <td className="text-right">
                      <Button
                        size="xs"
                        variant="destructive"
                        onClick={() => {
                          if (window.confirm(`Delete task ${t.name} and all its data?`))
                            remove.mutate(t.id);
                        }}
                      >
                        Delete
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
