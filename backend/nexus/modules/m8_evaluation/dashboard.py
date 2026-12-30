"""Dashboard aggregates: the cards and chart series the Dashboard page shows.

What this file does: reads the request log, evaluations, adapters and settings and computes
local share, cloud spend (actual and avoided), cost per thousand requests, quality per task
(base vs adapter vs cloud, including the tasks where the adapter lost; only rows of one
``metrics_version`` are compared), route share per day, routing precision and privacy stats.
Proposal: M8 Dashboard ("a dashboard that only ever shows the local model winning is a
marketing instrument rather than a measurement one").
Connects: ``router.py`` (``GET /api/v1/dashboard/summary``); M6 for precision, M7 for stats.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.settings_store import SettingsStore
from nexus.db.models.serving import Evaluation, RequestLog
from nexus.db.models.tasks import Task
from nexus.db.models.training import Adapter
from nexus.modules.m7_privacy.service import PrivacyService
from nexus.modules.m8_evaluation.cost import CostModel
from nexus.modules.m8_evaluation.metrics import metrics_version_of, primary_metric

SEED_BACKEND = "seed"  # rows inserted by the demo seed script carry this backend label
DAYS = 14


def quality_by_task(session: Session) -> list[dict[str, Any]]:
    """Latest base / adapter / cloud metric per task from the evaluations table.

    Only rows of one ``metrics_version`` are put side by side: the version of the task's
    newest base or adapter row. An older row scored differently (classify accuracy by exact
    match, before label mapping) is never compared with a newer one, so a delta never mixes
    two scoring rules.
    """
    tasks = {t.id: t for t in session.scalars(select(Task))}
    rows: dict[str, list[Evaluation]] = defaultdict(list)
    for ev in session.scalars(select(Evaluation).order_by(Evaluation.created_at.desc())):
        rows[ev.task_id].append(ev)
    points = []
    for task_id, task in tasks.items():
        metric = primary_metric(task.task_type)
        newest = next((ev for ev in rows[task_id] if ev.candidate in ("base", "adapter")), None)
        if newest is None:
            continue
        version = metrics_version_of(newest.metrics)
        latest: dict[str, Evaluation] = {}
        for ev in rows[task_id]:
            if metrics_version_of(ev.metrics) == version:
                latest.setdefault(ev.candidate, ev)
        base = latest.get("base")
        adapter = latest.get("adapter")
        cloud = latest.get("cloud")
        b = base.metrics.get(metric) if base else None
        a = adapter.metrics.get(metric) if adapter else None
        c = cloud.metrics.get(metric) if cloud else None
        source = adapter if adapter is not None else base
        n = int(source.metrics.get("n", 0)) if source is not None else 0
        points.append(
            {
                "task": task.slug,
                "task_id": task_id,
                "metric": metric,
                "base": b,
                "adapter": a,
                "cloud": c,
                "delta": round(a - b, 4) if a is not None and b is not None else None,
                "n": n,
            }
        )
    return points


def route_share_over_time(session: Session, days: int = DAYS) -> list[dict[str, Any]]:
    """Requests per route per day for the last ``days`` days (empty days included)."""
    since = datetime.now(UTC) - timedelta(days=days - 1)
    since = since.replace(hour=0, minute=0, second=0, microsecond=0)
    counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"specialist": 0, "generalist": 0, "cloud": 0}
    )
    for created_at, route in session.execute(
        select(RequestLog.created_at, RequestLog.route).where(RequestLog.created_at >= since)
    ):
        counts[created_at.strftime("%Y-%m-%d")][route] += 1
    out = []
    for i in range(days):
        day = (since + timedelta(days=i)).strftime("%Y-%m-%d")
        out.append({"day": day, **counts[day]})
    return out


def summary(
    session: Session,
    *,
    backend: str,
    model: str | None,
    demo_mode: bool,
    startup_warnings: list[str],
    precision: dict[str, Any],
) -> dict[str, Any]:
    """Build the full dashboard summary."""
    settings = SettingsStore(session).all(mask_secrets=False)
    cost = CostModel.from_settings(settings)
    total = int(session.scalar(select(func.count()).select_from(RequestLog)) or 0)
    by_route = {
        str(r): int(n)
        for r, n in session.execute(
            select(RequestLog.route, func.count()).group_by(RequestLog.route)
        )
    }
    local = by_route.get("specialist", 0) + by_route.get("generalist", 0)
    seeded = int(
        session.scalar(select(func.count()).where(RequestLog.backend == SEED_BACKEND)) or 0
    )
    cloud_spend = float(
        session.scalar(select(func.coalesce(func.sum(RequestLog.cost_usd), 0.0))) or 0.0
    )
    cloud_rows = int(by_route.get("cloud", 0))
    # Average tokens of a local request, priced as if it had gone to the cloud.
    avg_in, avg_out = session.execute(
        select(func.avg(RequestLog.tokens_in), func.avg(RequestLog.tokens_out)).where(
            RequestLog.route != "cloud"
        )
    ).one()
    avoided_per_request = cost.cloud_usd(int(avg_in or 0), int(avg_out or 0))
    if cloud_rows:
        avoided_per_request = max(avoided_per_request, cloud_spend / cloud_rows)
    local_latency_total_s = (
        float(
            session.scalar(
                select(func.coalesce(func.sum(RequestLog.latency_ms), 0.0)).where(
                    RequestLog.route != "cloud"
                )
            )
            or 0.0
        )
        / 1000
    )
    points = quality_by_task(session)
    latest_eval = session.scalar(
        select(Evaluation)
        .where(Evaluation.candidate == "adapter")
        .order_by(Evaluation.created_at.desc())
    )
    latest_point = next(
        (p for p in points if latest_eval and p["task_id"] == latest_eval.task_id), None
    )
    return {
        "backend": backend,
        "model": model,
        "demo_mode": demo_mode,
        "startup_warnings": startup_warnings,
        "requests_total": total,
        "requests_local": local,
        "local_share": round(local / total, 4) if total else 0.0,
        "requests_by_route": by_route,
        "seeded_requests": seeded,
        "cloud_spend_usd": round(cloud_spend, 6),
        "cloud_spend_avoided_usd": round(local * avoided_per_request, 6),
        "cost_per_1k_local_usd": round(
            cost.per_1k(cost.local_usd(local_latency_total_s), local), 6
        ),
        "cost_per_1k_cloud_usd": round(cost.per_1k(cloud_spend, cloud_rows), 6)
        if cloud_rows
        else round(avoided_per_request * 1000, 6),
        "active_adapters": int(
            session.scalar(select(func.count()).where(Adapter.is_active.is_(True))) or 0
        ),
        "latest_eval": latest_point,
        "quality_by_task": points,
        "honest_losses": [p for p in points if p["delta"] is not None and p["delta"] < 0],
        "route_share_over_time": route_share_over_time(session),
        "dispatch_precision": precision,
        "privacy": PrivacyService(session).stats(),
    }
