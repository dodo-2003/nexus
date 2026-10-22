/**
 * TaskWizardPage.tsx: the Blueprint questionnaire as a four-step form (M2 Blueprint Mode).
 * Steps: 1 objective and type, 2 shape and tone, 3 five to twenty worked examples, 4 review.
 * On submit it calls POST /api/v1/tasks/blueprint and opens the new task.
 * Connects: routed at /tasks/new; useCreateFromBlueprint in src/api/hooks/useTasks.ts.
 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";

import { useCreateFromBlueprint } from "@/api/hooks/useTasks";
import type { BlueprintIn, ExampleIn } from "@/api/hooks/useTasks";

const STEPS = ["Objective", "Shape and tone", "Examples", "Review"] as const;

/** The wizard. */
export function TaskWizardPage() {
  const navigate = useNavigate();
  const create = useCreateFromBlueprint();
  const [step, setStep] = useState(0);
  const [form, setForm] = useState({
    name: "",
    objective: "",
    task_type: "classify" as BlueprintIn["task_type"],
    labels: "",
    fields: "",
    input_shape: "",
    output_shape: "",
    tone: "",
    format_rules: "",
    edge_cases: "",
  });
  const [examples, setExamples] = useState<ExampleIn[]>(
    Array.from({ length: 5 }, () => ({ input: "", output: "" })),
  );

  function update<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  const filled = examples.filter((e) => e.input.trim() && e.output.trim());
  const list = (s: string) =>
    s
      .split(/[\n,]/)
      .map((x) => x.trim())
      .filter(Boolean);

  const body: BlueprintIn = {
    name: form.name,
    objective: form.objective,
    task_type: form.task_type,
    labels: form.task_type === "classify" && form.labels ? list(form.labels) : null,
    fields: form.task_type === "extract" ? list(form.fields) : null,
    input_shape: form.input_shape,
    output_shape: form.output_shape,
    tone: form.tone,
    format_rules: form.format_rules,
    edge_cases: list(form.edge_cases),
    examples: filled,
  };

  const canNext =
    step === 0
      ? form.name.trim().length >= 2 && form.objective.trim().length >= 10
      : step === 2
        ? filled.length >= 5 && filled.length <= 20
        : true;

  function submit() {
    create.mutate(body, { onSuccess: (data) => navigate(`/tasks/${data.task.id}`) });
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="New task"
        module="M2"
        description="Blueprint Mode: describe the task and give a few worked examples; the synthetic engine does the rest."
      />
      <ol className="flex gap-2 text-sm">
        {STEPS.map((label, i) => (
          <li
            key={label}
            className={i === step ? "font-semibold" : "text-muted-foreground"}
            aria-current={i === step ? "step" : undefined}
          >
            {i + 1}. {label}
          </li>
        ))}
      </ol>

      <Card>
        <CardHeader>
          <CardTitle>{STEPS[step]}</CardTitle>
          <CardDescription>
            {step === 0 ? "What should the specialist do?" : null}
            {step === 1
              ? "What do inputs and good outputs look like? Optional but helps the teacher."
              : null}
            {step === 2
              ? "Five to twenty real examples. Two or more are reserved as held-out before anything else happens."
              : null}
            {step === 3 ? "Check and create." : null}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {step === 0 ? (
            <>
              <div className="space-y-1">
                <Label htmlFor="w-name">Name</Label>
                <Input
                  id="w-name"
                  value={form.name}
                  onChange={(e) => update("name", e.target.value)}
                  placeholder="Support ticket classifier"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="w-objective">Objective</Label>
                <Textarea
                  id="w-objective"
                  value={form.objective}
                  onChange={(e) => update("objective", e.target.value)}
                  placeholder="Classify a customer support message into one of eight categories."
                />
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="w-type">Task type</Label>
                  <NativeSelect
                    id="w-type"
                    value={form.task_type}
                    onChange={(e) =>
                      update("task_type", e.target.value as BlueprintIn["task_type"])
                    }
                  >
                    <option value="classify">classify: pick one label</option>
                    <option value="extract">extract: pull out fields as JSON</option>
                    <option value="rewrite">rewrite: transform the text</option>
                    <option value="generate">generate: produce new text</option>
                  </NativeSelect>
                </div>
                {form.task_type === "classify" ? (
                  <div className="space-y-1">
                    <Label htmlFor="w-labels">
                      Labels (comma separated; blank = infer from examples)
                    </Label>
                    <Input
                      id="w-labels"
                      value={form.labels}
                      onChange={(e) => update("labels", e.target.value)}
                      placeholder="billing, bug, account, …"
                    />
                  </div>
                ) : null}
                {form.task_type === "extract" ? (
                  <div className="space-y-1">
                    <Label htmlFor="w-fields">Fields (comma separated)</Label>
                    <Input
                      id="w-fields"
                      value={form.fields}
                      onChange={(e) => update("fields", e.target.value)}
                      placeholder="total, due_date, vendor"
                    />
                  </div>
                ) : null}
              </div>
            </>
          ) : null}

          {step === 1 ? (
            <>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="w-in">Inputs look like</Label>
                  <Textarea
                    id="w-in"
                    value={form.input_shape}
                    onChange={(e) => update("input_shape", e.target.value)}
                    placeholder="One to three sentences from a customer, often informal."
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="w-out">Good outputs look like</Label>
                  <Textarea
                    id="w-out"
                    value={form.output_shape}
                    onChange={(e) => update("output_shape", e.target.value)}
                    placeholder="The category name only."
                  />
                </div>
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-1">
                  <Label htmlFor="w-tone">Tone</Label>
                  <Input
                    id="w-tone"
                    value={form.tone}
                    onChange={(e) => update("tone", e.target.value)}
                    placeholder="terse"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="w-format">Format rules</Label>
                  <Input
                    id="w-format"
                    value={form.format_rules}
                    onChange={(e) => update("format_rules", e.target.value)}
                    placeholder="lower-case label, no punctuation"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="w-edge">Edge cases (one per line)</Label>
                <Textarea
                  id="w-edge"
                  value={form.edge_cases}
                  onChange={(e) => update("edge_cases", e.target.value)}
                  placeholder={"messages in two languages\nmessages that fit two categories"}
                />
              </div>
            </>
          ) : null}

          {step === 2 ? (
            <div className="space-y-2">
              {examples.map((ex, i) => (
                <div key={i} className="grid gap-2 md:grid-cols-[1fr_1fr_auto]">
                  <Input
                    aria-label={`Example ${i + 1} input`}
                    placeholder="input"
                    value={ex.input}
                    onChange={(e) =>
                      setExamples((xs) =>
                        xs.map((x, j) => (j === i ? { ...x, input: e.target.value } : x)),
                      )
                    }
                  />
                  <Input
                    aria-label={`Example ${i + 1} output`}
                    placeholder="output"
                    value={ex.output}
                    onChange={(e) =>
                      setExamples((xs) =>
                        xs.map((x, j) => (j === i ? { ...x, output: e.target.value } : x)),
                      )
                    }
                  />
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setExamples((xs) => xs.filter((_, j) => j !== i))}
                    disabled={examples.length <= 1}
                  >
                    Remove
                  </Button>
                </div>
              ))}
              <div className="flex items-center gap-3">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={examples.length >= 20}
                  onClick={() => setExamples((xs) => [...xs, { input: "", output: "" }])}
                >
                  Add row
                </Button>
                <span className="text-xs text-muted-foreground">
                  {filled.length} of 5 to 20 filled in
                </span>
              </div>
            </div>
          ) : null}

          {step === 3 ? (
            <pre className="max-h-96 overflow-auto rounded bg-muted p-3 text-xs">
              {JSON.stringify(body, null, 2)}
            </pre>
          ) : null}

          {create.isError ? (
            <p className="text-sm text-destructive">{create.error.message}</p>
          ) : null}

          <div className="flex justify-between">
            <Button variant="outline" disabled={step === 0} onClick={() => setStep((s) => s - 1)}>
              Back
            </Button>
            {step < STEPS.length - 1 ? (
              <Button disabled={!canNext} onClick={() => setStep((s) => s + 1)}>
                Next
              </Button>
            ) : (
              <Button disabled={create.isPending} onClick={submit}>
                {create.isPending ? "Creating…" : "Create task"}
              </Button>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
