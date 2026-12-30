"""The cost model: what a request costs locally (electricity) and in the cloud (tokens).

What this file does: turns settings (token prices per 1k, local watts, tariff per kWh) into
per-request and per-thousand-request dollar figures, so the dashboard can compare the two
honestly. An evaluation prices its local candidates from its energy reading (``energy_usd``:
Wh x tariff, measured by a real meter or the estimate's watts x wall seconds); the dashboard
prices logged local requests from their latency (``local_usd``: watts x seconds); cloud cost
comes from tokens.
Proposal: M8 ("cost per thousand requests"), the costing section's break-even analysis.
Connects: ``service.py`` (evaluations, with ``energy.py`` readings) and ``dashboard.py``
(aggregates); settings ``token_prices_usd_per_1k``, ``local_power_watts``,
``electricity_usd_per_kwh``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class CostModel:
    """Prices and power figures from the settings."""

    input_usd_per_1k: float
    output_usd_per_1k: float
    local_power_watts: float
    electricity_usd_per_kwh: float

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> CostModel:
        """Build from the settings dict (``SettingsStore.all``)."""
        prices = settings.get("token_prices_usd_per_1k") or {}
        return cls(
            input_usd_per_1k=float(prices.get("input", 0.0)),
            output_usd_per_1k=float(prices.get("output", 0.0)),
            local_power_watts=float(settings.get("local_power_watts", 30.0)),
            electricity_usd_per_kwh=float(settings.get("electricity_usd_per_kwh", 0.25)),
        )

    def cloud_usd(self, tokens_in: int, tokens_out: int) -> float:
        """Dollars for one cloud call."""
        return tokens_in / 1000 * self.input_usd_per_1k + tokens_out / 1000 * self.output_usd_per_1k

    def local_usd(self, seconds: float) -> float:
        """Electricity for ``seconds`` of local compute: watts x seconds -> kWh x tariff."""
        return self.local_power_watts * seconds / 3600 / 1000 * self.electricity_usd_per_kwh

    def energy_usd(self, watt_hours: float) -> float:
        """Electricity for a measured energy figure: Wh -> kWh x tariff.

        Args:
            watt_hours: Energy read by a real meter (``EnergyReading.energy_wh``).

        Returns:
            Dollars at ``electricity_usd_per_kwh``.
        """
        return watt_hours / 1000 * self.electricity_usd_per_kwh

    @staticmethod
    def per_1k(total_usd: float, n: int) -> float:
        """Scale a total over ``n`` requests to a thousand requests."""
        return total_usd / n * 1000 if n else 0.0
