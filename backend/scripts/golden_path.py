"""Run the golden path (plan section 5) against a live NEXUS API and report each step.

What this file does: a small client that walks the eight steps end to end with plain HTTP:
start, create task, synthesise, train, register, serve, evaluate, govern. Steps 6 to 8 are
added as their phases land (``--until`` stops early). CI runs it on the mock and torch
backends; on the M3 Max it is the mlx acceptance check.
Proposal: the P1 to P3 vertical slice ("one true end-to-end path").
Connects: ``make golden-path BACKEND=mock|torch|mlx`` (the API must be running with that
backend, e.g. ``NEXUS_BACKEND=torch make api``).

Usage: ``uv run python scripts/golden_path.py --backend mlx [--base-url http://127.0.0.1:8000]
[--iters 100] [--until train]``
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

import httpx

SUPPORT_EXAMPLES = [
    ("My invoice shows a double charge this month", "billing"),
    ("The app crashes every time I open settings", "bug"),
    ("I cannot log in to my account anymore", "account"),
    ("Could you add a dark mode to the dashboard", "feature"),
    ("My order has not arrived after two weeks", "shipping"),
    ("I want my money back for the broken headphones", "refund"),
    ("How do I export my data to CSV", "howto"),
    ("Your support agent was very helpful, thanks", "feedback"),
]
STEPS = ["start", "task", "synthesise", "train", "register", "serve", "evaluate", "govern"]


class Golden:
    """One run of the golden path."""

    def __init__(self, base_url: str, backend: str, iters: int | None, api_key: str | None) -> None:
        """Create the client."""
        headers = {"X-API-Key": api_key} if api_key else {}
        self.http = httpx.Client(base_url=base_url, timeout=120, headers=headers)
        self.backend = backend
        self.iters = iters
        self.state: dict[str, Any] = {}
        self.t0 = time.perf_counter()

    def ok(self, step: str, detail: str) -> None:
        """Print a green tick line."""
        print(f"  ✓ {step:<10} {detail}  [{time.perf_counter() - self.t0:5.1f}s]")

    def wait_job(self, job_id: str, timeout: float) -> dict[str, Any]:
        """Poll a job until it ends; raise on failure."""
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            job = self.http.get(f"/api/v1/jobs/{job_id}").json()
            if job["message"] != last:
                last = job["message"]
                print(f"      · {job['status']:<9} {int(job['progress'] * 100):3d}%  {last}")
            if job["status"] in ("succeeded", "failed", "cancelled"):
                if job["status"] != "succeeded":
                    raise SystemExit(f"job {job_id} {job['status']}: {job.get('error')}")
                return job
            time.sleep(1.0)
        raise SystemExit(f"job {job_id} did not finish within {timeout}s")

    # --- steps ---------------------------------------------------------------------------

    def start(self) -> None:
        """1. The API is up on the expected backend with a profile stored."""
        health = self.http.get("/api/v1/health").json()
        if health["backend"] != self.backend:
            raise SystemExit(f"API runs backend {health['backend']!r}, expected {self.backend!r}")
        profile = self.http.get("/api/v1/hardware/profile").json()
        self.ok(
            "start",
            f"{health['backend']} / {health['model_loaded']} on a {profile['tier']} machine "
            f"({profile['chip']})",
        )

    def task(self) -> None:
        """2. Create the support-ticket classifier (two of eight examples held out)."""
        slug = f"support-ticket-classifier-{int(time.time())}"
        body = {
            "name": slug,
            "objective": (
                "Classify a customer support message into exactly one of eight categories."
            ),
            "task_type": "classify",
            "input_shape": "One to three sentences written by a customer.",
            "output_shape": "The category name only, lower-case.",
            "tone": "terse",
            "edge_cases": ["messages that mention two problems", "very short messages"],
            "examples": [{"input": i, "output": o} for i, o in SUPPORT_EXAMPLES],
        }
        r = self.http.post("/api/v1/tasks/blueprint", json=body)
        r.raise_for_status()
        task = r.json()["task"]
        assert task["counts"]["held_out"] == 2, task["counts"]
        self.state["task"] = task
        self.ok("task", f"{task['slug']} ({task['counts']['train']} train, 2 held out)")

    def synthesise(self) -> None:
        """3. Expand to ~60 examples with the local teacher; read the health report."""
        r = self.http.post(
            "/api/v1/datasets/generate",
            json={"task_id": self.state["task"]["id"], "target_size": 60},
        )
        r.raise_for_status()
        job = self.wait_job(r.json()["id"], timeout=900)
        dataset = self.http.get(f"/api/v1/datasets/{job['result']['dataset_id']}").json()
        self.state["dataset"] = dataset
        h = dataset["health_report"]
        self.ok(
            "synthesise",
            f"{dataset['n_train']} train / {dataset['n_valid']} valid; "
            f"kept {h['kept']} of {h['generated']}, held-out excluded {h['held_out_excluded']}",
        )

    def train(self) -> None:
        """4. Train an adapter in the worker subprocess and watch the loss."""
        body: dict[str, Any] = {
            "task_id": self.state["task"]["id"],
            "dataset_id": self.state["dataset"]["id"],
            "preset": "small",
        }
        if self.iters:
            body["iters"] = self.iters
        r = self.http.post("/api/v1/training/runs", json=body)
        r.raise_for_status()
        run = r.json()
        self.wait_job(run["job_id"], timeout=3600)
        run = self.http.get(f"/api/v1/training/runs/{run['id']}").json()
        if run["status"] != "succeeded":
            raise SystemExit(f"run {run['status']}: {run.get('error')}")
        self.state["run"] = run
        m = run["metrics"]
        curve = m.get("train_loss", [])
        first, last = (curve[0][1], curve[-1][1]) if curve else (None, None)
        self.ok(
            "train",
            f"{run['backend']} {run['precision']} on {run['base_model']}: "
            f"loss {first} -> {last} in {m.get('duration_s')}s, "
            f"peak {round(m.get('peak_memory_mb') or 0)} MB",
        )

    def register(self) -> None:
        """5. The adapter is registered and active; measure swap latency."""
        adapter = self.http.get(f"/api/v1/adapters/{self.state['run']['adapter_id']}").json()
        assert adapter["is_active"], adapter
        bench = self.http.post(
            f"/api/v1/adapters/{adapter['id']}/benchmark-swap", params={"rounds": 5}
        ).json()
        runtime = self.http.get("/api/v1/runtime").json()
        self.state["adapter"] = adapter
        self.ok(
            "register",
            f"{adapter['name']} v{adapter['version']} ({adapter['size_bytes'] // 1024} KB); "
            f"swap cold {bench['cold_ms']} ms, warm p50 {bench['warm_ms_p50']} ms; "
            f"runtime p50 {runtime['swap_p50_ms']} ms",
        )

    def serve(self) -> None:
        """6. Three requests, three routes: specialist, generalist, cloud (with redaction)."""
        self.http.patch("/api/v1/dispatch/settings", json={"hard_local": False}).raise_for_status()

        def chat(text: str, **extra: Any) -> dict[str, Any]:
            r = self.http.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": text}], **extra},
            )
            r.raise_for_status()
            return r.json()

        a = chat("My invoice was charged twice this month, please refund the duplicate payment")
        b = chat("Write a haiku about the autumn moon over Lahore")
        c = chat(
            "The invoice crashes my account login and the refund shipping feature feedback howto; "
            "email me at sam.jones@example.com or call +92 300 1234567"
        )
        routes = [x["x_nexus"]["route"] for x in (a, b, c)]
        if self.backend == "mock" and routes != ["specialist", "generalist", "cloud"]:
            raise SystemExit(f"expected specialist/generalist/cloud on mock, got {routes}")
        for x in (a, b, c):
            n = x["x_nexus"]
            print(
                f"      · {n['route']:<10} match {n['task_match_score']} conf {n['confidence']} "
                f"redactions {n['redactions']} refused={n['escalation_refused']} "
                f"({n['refusal_reason']}) {n['latency_ms']} ms"
            )
        log = self.http.get("/api/v1/requests").json()
        self.state["serve"] = {"routes": routes, "log_total": log["total"]}
        self.ok("serve", f"routes {routes}; {log['total']} rows in the request log")

    def evaluate(self) -> None:
        """7. Base vs adapter on the held-out examples; the dashboard shows the delta."""
        r = self.http.post(
            "/api/v1/evaluations",
            json={"task_id": self.state["task"]["id"], "adapter_id": self.state["adapter"]["id"]},
        )
        r.raise_for_status()
        job = self.wait_job(r.json()["id"], timeout=900)
        summary = job["result"]["summary"]
        metric = job["result"]["metric"]
        dashboard = self.http.get("/api/v1/dashboard/summary").json()
        self.state["evaluate"] = job["result"]
        losses = ", ".join(p["task"] for p in dashboard["honest_losses"]) or "none"
        self.ok(
            "evaluate",
            f"{metric}: base {summary['base'][metric]} vs adapter {summary['adapter'][metric]} "
            f"(delta {job['result']['delta']}); dashboard local share "
            f"{dashboard['local_share']}, losses reported: {losses}",
        )

    def govern(self) -> None:
        """8. Switch to Lab Mode, run code in the sandbox, verify the audit chain."""
        policies = {p["name"]: p for p in self.http.get("/api/v1/policies").json()}
        refused = self.http.post("/api/v1/sandbox/execute", json={"code": "print('hello')"})
        if policies["Study Mode"]["is_active"] and refused.status_code != 403:
            raise SystemExit("Study Mode should refuse execution")
        self.http.post(f"/api/v1/policies/{policies['Lab Mode']['id']}/activate").raise_for_status()
        ran = self.http.post("/api/v1/sandbox/execute", json={"code": "print('hello')"})
        ran.raise_for_status()
        if ran.json()["stdout"].strip() != "hello":
            raise SystemExit(f"unexpected sandbox output: {ran.json()}")
        verify = self.http.get("/api/v1/audit/verify").json()
        if not verify["ok"]:
            raise SystemExit(f"audit chain broken: {verify}")
        self.state["govern"] = {"audit_seq": ran.json()["audit_seq"], "verify": verify}
        self.ok(
            "govern",
            f"Lab Mode ran code (audit #{ran.json()['audit_seq']}); "
            f"chain intact over {verify['length']} rows",
        )


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the steps in order."""
    parser = argparse.ArgumentParser(description="NEXUS golden path")
    parser.add_argument("--backend", default="mock", choices=["mock", "torch", "mlx"])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--iters", type=int, default=None, help="Override training iterations")
    parser.add_argument("--until", default="govern", choices=STEPS, help="Last step to run")
    parser.add_argument("--api-key", default=None, help="X-API-Key for the cloud demo")
    parser.add_argument("--json", action="store_true", help="Print the collected state at the end")
    args = parser.parse_args(argv)

    g = Golden(args.base_url, args.backend, args.iters, args.api_key)
    print(f"NEXUS golden path on {args.backend} at {args.base_url}")
    for step in STEPS[: STEPS.index(args.until) + 1]:
        getattr(g, step)()
    print(f"all steps up to '{args.until}' passed in {time.perf_counter() - g.t0:.1f}s")
    if args.json:
        print(json.dumps(g.state, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
