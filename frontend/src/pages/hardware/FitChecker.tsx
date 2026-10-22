/**
 * FitChecker.tsx: the "Will model X fit?" form on the Hardware page (M1).
 * Lets the user pick a catalogue model, a backend, and what-if overrides (memory, batch,
 * sequence length) and shows the predictor's verdict with every term of the formula.
 * Connects: POST /api/v1/hardware/recommend through useRecommend().
 */
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/shared/NativeSelect";

import { useRecommend } from "@/api/hooks/useHardware";
import type { CatalogModel } from "@/api/hooks/useHardware";

import { FeasibilityView } from "./FeasibilityView";

interface FitCheckerProps {
  models: CatalogModel[];
  defaultBackend: string;
}

/** The what-if form and its result. */
export function FitChecker({ models, defaultBackend }: FitCheckerProps) {
  const [modelId, setModelId] = useState("qwen2.5-0.5b-4bit");
  const [backend, setBackend] = useState(defaultBackend);
  const [memory, setMemory] = useState("");
  const [batch, setBatch] = useState("");
  const [seqLen, setSeqLen] = useState("");
  const recommend = useRecommend();

  function submit() {
    recommend.mutate({
      model_id: modelId,
      backend,
      total_memory_gb: memory ? Number(memory) : null,
      batch_size: batch ? Number(batch) : null,
      seq_len: seqLen ? Number(seqLen) : null,
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Will model X fit?</CardTitle>
        <CardDescription>
          Leave the what-if fields empty to use this machine as it is right now.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 md:grid-cols-5">
          <div className="space-y-1 md:col-span-2">
            <Label htmlFor="fit-model">Model</Label>
            <NativeSelect
              id="fit-model"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
            >
              {models
                .filter((m) => m.family !== "mock")
                .map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name}
                  </option>
                ))}
            </NativeSelect>
          </div>
          <div className="space-y-1">
            <Label htmlFor="fit-backend">Backend</Label>
            <NativeSelect
              id="fit-backend"
              value={backend}
              onChange={(e) => setBackend(e.target.value)}
            >
              <option value="mlx">mlx</option>
              <option value="torch">torch</option>
            </NativeSelect>
          </div>
          <div className="space-y-1">
            <Label htmlFor="fit-memory">What-if memory (GB)</Label>
            <Input
              id="fit-memory"
              inputMode="numeric"
              placeholder="e.g. 16"
              value={memory}
              onChange={(e) => setMemory(e.target.value)}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label htmlFor="fit-batch">Batch</Label>
              <Input id="fit-batch" value={batch} onChange={(e) => setBatch(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="fit-seq">Seq len</Label>
              <Input id="fit-seq" value={seqLen} onChange={(e) => setSeqLen(e.target.value)} />
            </div>
          </div>
        </div>
        <Button onClick={submit} disabled={recommend.isPending}>
          {recommend.isPending ? "Predicting…" : "Check"}
        </Button>
        {recommend.isError ? <p className="text-sm text-destructive">Prediction failed.</p> : null}
        {recommend.data ? (
          <div className="space-y-2 rounded-md border p-4">
            <FeasibilityView feasibility={recommend.data.feasibility} />
            <p className="text-xs text-muted-foreground">
              M1 would pick <strong>{recommend.data.model_id}</strong> on a {recommend.data.tier}{" "}
              machine. Formula: {recommend.data.formula}
            </p>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
