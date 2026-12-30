"""Key-value settings stored in the database (the user-changeable half of configuration).

What this file does: wraps the ``settings`` table so services read typed values with defaults
and the API can list and patch them. Secrets (keys ending in ``_key``) are stored but masked
when listed.
Proposal: all modules; Settings page; plan 4.3 ``settings`` table.
Connects: ``m6_dispatcher`` (escalation budget, hard_local, thresholds), ``m2_acquisition``
(capture on/off, upstream URL), ``m8_evaluation`` (token prices), the settings router.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.db.models.jobs import Setting

# Every setting the UI exposes, with its default. Keys ending in "_key" are secrets.
DEFAULTS: dict[str, Any] = {
    "backend_preference": "auto",
    "model_preference": None,
    "cloud_provider": "mock",
    "cloud_base_url": "https://api.openai.com/v1",
    "cloud_model": "gpt-4o-mini",
    "cloud_api_key": None,
    "escalation_budget_per_day": 50,
    "hard_local": False,
    "task_match_threshold": 0.35,
    "confidence_threshold": -1.0,
    "confidence_signal": "mean_logprob",
    "sensitivity_threshold": 6,
    "understudy_capture_enabled": False,
    "understudy_upstream_base_url": "https://api.openai.com/v1",
    "understudy_upstream_api_key": None,
    "token_prices_usd_per_1k": {"input": 0.0025, "output": 0.01},
    "local_power_watts": 30.0,
    "electricity_usd_per_kwh": 0.25,
    # M8 energy meter: auto | macmon | powermetrics | rapl | nvidia | estimate
    # (env NEXUS_ENERGY_METER wins over this; see m8_evaluation/energy.py).
    "energy_meter": "auto",
}

SECRET_SUFFIX = "_key"
MASK = "********"


def is_secret(key: str) -> bool:
    """True for keys that hold credentials (never returned in clear)."""
    return key.endswith(SECRET_SUFFIX)


class SettingsStore:
    """Typed access to the ``settings`` table."""

    def __init__(self, session: Session) -> None:
        """Bind to an open session (the caller commits)."""
        self._session = session

    def get(self, key: str) -> Any:
        """Return the stored value for ``key``, or its default.

        Args:
            key: One of the ``DEFAULTS`` keys.

        Returns:
            The value (any JSON type).
        """
        row = self._session.scalar(select(Setting).where(Setting.key == key))
        if row is None:
            return DEFAULTS.get(key)
        return row.value.get("value")

    def set(self, key: str, value: Any) -> None:
        """Store ``value`` under ``key`` (insert or update)."""
        row = self._session.scalar(select(Setting).where(Setting.key == key))
        if row is None:
            self._session.add(Setting(key=key, value={"value": value}))
        else:
            row.value = {"value": value}
        self._session.flush()

    def all(self, *, mask_secrets: bool = True) -> dict[str, Any]:
        """Return every known setting (defaults filled in), secrets masked by default."""
        values = dict(DEFAULTS)
        for row in self._session.scalars(select(Setting)):
            values[row.key] = row.value.get("value")
        if mask_secrets:
            for key in values:
                if is_secret(key) and values[key]:
                    values[key] = MASK
        return values

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Apply several changes; unknown keys are rejected by the caller's schema.

        Args:
            changes: key -> new value. A secret set to the mask string is left untouched.

        Returns:
            The full settings dict after the update, secrets masked.
        """
        for key, value in changes.items():
            if is_secret(key) and value == MASK:
                continue
            self.set(key, value)
        return self.all()
