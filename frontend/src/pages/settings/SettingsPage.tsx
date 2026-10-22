/**
 * SettingsPage.tsx: the "Settings" page. Proposal modules: all (M1 backend, M5 model,
 * M6 escalation budget and hard-local, M7 sensitivity, M2 Understudy upstream, M8 prices).
 * Edits the server-side settings (secrets are write-only) and the demo API key kept in
 * localStorage. Connects: useSettings / useUpdateSettings, useCatalogModels, useLoadModel.
 */
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { NativeSelect } from "@/components/shared/NativeSelect";
import { PageHeader } from "@/components/shared/PageHeader";

import { getApiKey, setApiKey } from "@/api/client";
import { useCatalogModels } from "@/api/hooks/useHardware";
import { useLoadModel, useRuntime } from "@/api/hooks/useRuntime";
import { useSettings, useUpdateSettings } from "@/api/hooks/useSettings";
import type { Settings, SettingsPatch } from "@/api/hooks/useSettings";

/** The Settings page. */
export function SettingsPage() {
  const settings = useSettings();
  const update = useUpdateSettings();
  const catalog = useCatalogModels();
  const runtime = useRuntime();
  const loadModel = useLoadModel();
  const [draft, setDraft] = useState<SettingsPatch>({});
  const [demoKey, setDemoKey] = useState(getApiKey() ?? "");
  const [savedAt, setSavedAt] = useState<string | null>(null);

  if (settings.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (settings.isError || !settings.data)
    return <p className="text-destructive">Could not load settings.</p>;
  // The draft only ever holds values of the right shape for its key, so the cast is safe.
  const s: Settings = { ...settings.data, ...(draft as Partial<Settings>) };

  function set<K extends keyof SettingsPatch>(key: K, value: SettingsPatch[K]) {
    setDraft((d) => ({ ...d, [key]: value }));
  }

  function save() {
    update.mutate(draft, {
      onSuccess: () => {
        setDraft({});
        setSavedAt(new Date().toLocaleTimeString());
      },
    });
  }

  const dirty = Object.keys(draft).length > 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        module="all"
        description="Server settings are stored in the database; secrets are write-only."
        actions={
          <Button onClick={save} disabled={!dirty || update.isPending}>
            {update.isPending ? "Saving…" : "Save changes"}
          </Button>
        }
      />
      {update.isError ? <p className="text-sm text-destructive">Save failed.</p> : null}
      {savedAt ? <p className="text-sm text-muted-foreground">Saved at {savedAt}.</p> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Backend and model (M1, M5)</CardTitle>
            <CardDescription>
              Preferences apply on the next API start; "Load now" switches the resident model
              immediately.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1">
              <Label htmlFor="backend-pref">Backend preference</Label>
              <NativeSelect
                id="backend-pref"
                value={s.backend_preference}
                onChange={(e) =>
                  set("backend_preference", e.target.value as SettingsPatch["backend_preference"])
                }
              >
                <option value="auto">auto (M1 picks)</option>
                <option value="mlx">mlx (Apple Silicon)</option>
                <option value="torch">torch (any OS)</option>
                <option value="mock">mock (no model)</option>
              </NativeSelect>
            </div>
            <div className="space-y-1">
              <Label htmlFor="model-pref">Model preference</Label>
              <NativeSelect
                id="model-pref"
                value={s.model_preference ?? ""}
                onChange={(e) => set("model_preference", e.target.value || null)}
              >
                <option value="">M1 recommendation</option>
                {(catalog.data ?? []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.licence}){m.fits ? ` · ${m.fits.replace("_", " ")}` : ""}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="flex items-center gap-3">
              <Button
                variant="outline"
                disabled={!s.model_preference || loadModel.isPending}
                onClick={() => s.model_preference && loadModel.mutate(s.model_preference)}
              >
                {loadModel.isPending ? "Loading model…" : "Load now"}
              </Button>
              <span className="text-xs text-muted-foreground">
                Resident: {runtime.data?.model_loaded ? runtime.data.model_id : "none"} on{" "}
                {runtime.data?.backend ?? "?"}
              </span>
            </div>
            {loadModel.isError ? (
              <p className="text-sm text-destructive">
                Load failed. The backend may not have weights for that model.
              </p>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Cloud escalation (M6, M7)</CardTitle>
            <CardDescription>
              Where escalated requests go, how many per day, and whether any may leave at all.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-center justify-between">
              <Label htmlFor="hard-local">Hard-local mode (no request ever leaves)</Label>
              <Switch
                id="hard-local"
                checked={s.hard_local}
                onCheckedChange={(v) => set("hard_local", v)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="budget">Escalation budget (requests per day)</Label>
              <Input
                id="budget"
                type="number"
                min={0}
                value={s.escalation_budget_per_day}
                onChange={(e) => set("escalation_budget_per_day", Number(e.target.value))}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label htmlFor="cloud-provider">Provider</Label>
                <NativeSelect
                  id="cloud-provider"
                  value={s.cloud_provider}
                  onChange={(e) =>
                    set("cloud_provider", e.target.value as SettingsPatch["cloud_provider"])
                  }
                >
                  <option value="mock">mock (canned reply)</option>
                  <option value="openai_compatible">OpenAI-compatible</option>
                </NativeSelect>
              </div>
              <div className="space-y-1">
                <Label htmlFor="cloud-model">Cloud model</Label>
                <Input
                  id="cloud-model"
                  value={s.cloud_model}
                  onChange={(e) => set("cloud_model", e.target.value)}
                />
              </div>
            </div>
            <div className="space-y-1">
              <Label htmlFor="cloud-url">Base URL</Label>
              <Input
                id="cloud-url"
                value={s.cloud_base_url}
                onChange={(e) => set("cloud_base_url", e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="cloud-key">API key (write-only)</Label>
              <Input
                id="cloud-key"
                type="password"
                placeholder={s.cloud_api_key ? "stored (enter to replace)" : "not set"}
                value={draft.cloud_api_key ?? ""}
                onChange={(e) => set("cloud_api_key", e.target.value)}
              />
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div className="space-y-1">
                <Label htmlFor="t-match">Task match ≥</Label>
                <Input
                  id="t-match"
                  type="number"
                  step="0.05"
                  value={s.task_match_threshold}
                  onChange={(e) => set("task_match_threshold", Number(e.target.value))}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="t-conf">Confidence ≥ (log-prob)</Label>
                <Input
                  id="t-conf"
                  type="number"
                  step="0.1"
                  value={s.confidence_threshold}
                  onChange={(e) => set("confidence_threshold", Number(e.target.value))}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="t-sens">Sensitivity limit</Label>
                <Input
                  id="t-sens"
                  type="number"
                  value={s.sensitivity_threshold}
                  onChange={(e) => set("sensitivity_threshold", Number(e.target.value))}
                />
              </div>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Cost model (M8)</CardTitle>
            <CardDescription>
              Token prices for the cloud model; watts and tariff for local.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label htmlFor="p-in">Input $ / 1k tokens</Label>
              <Input
                id="p-in"
                type="number"
                step="0.0001"
                value={s.token_prices_usd_per_1k.input}
                onChange={(e) =>
                  set("token_prices_usd_per_1k", {
                    ...s.token_prices_usd_per_1k,
                    input: Number(e.target.value),
                  })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="p-out">Output $ / 1k tokens</Label>
              <Input
                id="p-out"
                type="number"
                step="0.0001"
                value={s.token_prices_usd_per_1k.output}
                onChange={(e) =>
                  set("token_prices_usd_per_1k", {
                    ...s.token_prices_usd_per_1k,
                    output: Number(e.target.value),
                  })
                }
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="watts">Local power (W)</Label>
              <Input
                id="watts"
                type="number"
                value={s.local_power_watts}
                onChange={(e) => set("local_power_watts", Number(e.target.value))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="kwh">Electricity $ / kWh</Label>
              <Input
                id="kwh"
                type="number"
                step="0.01"
                value={s.electricity_usd_per_kwh}
                onChange={(e) => set("electricity_usd_per_kwh", Number(e.target.value))}
              />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Demo API key</CardTitle>
            <CardDescription>
              Only needed on the public demo, where changes require <code>X-API-Key</code>. Kept in
              this browser only.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex items-end gap-3">
            <div className="flex-1 space-y-1">
              <Label htmlFor="demo-key">X-API-Key</Label>
              <Input
                id="demo-key"
                type="password"
                value={demoKey}
                onChange={(e) => setDemoKey(e.target.value)}
              />
            </div>
            <Button variant="outline" onClick={() => setApiKey(demoKey || null)}>
              Store
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
