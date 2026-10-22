"""The ``hardware_profiles`` table: one M1 snapshot per API startup.

What this file does: records what M1 Hardware Autopilot measured and decided, so later runs
can be compared with the machine they ran on and the feasibility predictor can be validated.
Proposal: M1 Hardware Autopilot.
Connects: written by ``m1_autopilot.service`` at startup; read by ``GET /api/v1/hardware/profile``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from nexus.db.base import Base, IdTimestampMixin


class HardwareProfile(IdTimestampMixin, Base):
    """What the machine looks like and what M1 recommended for it."""

    __tablename__ = "hardware_profiles"

    platform: Mapped[str] = mapped_column(String(32))  # darwin / linux / win32
    os_version: Mapped[str] = mapped_column(String(128))
    chip: Mapped[str] = mapped_column(String(128))  # "Apple M3 Max", "Intel(R) Core(TM) i7"
    cpu_cores: Mapped[int] = mapped_column(Integer)
    total_memory_gb: Mapped[float] = mapped_column(Float)
    available_memory_gb: Mapped[float] = mapped_column(Float)
    gpu: Mapped[str | None] = mapped_column(String(128))  # "apple-unified", "NVIDIA ...", None
    gpu_memory_gb: Mapped[float | None] = mapped_column(Float)
    free_disk_gb: Mapped[float] = mapped_column(Float)
    tier: Mapped[str] = mapped_column(String(16))  # entry / mid / bench (proposal Table 2)
    backend_selected: Mapped[str] = mapped_column(String(16))  # mlx / torch / mock
    backends_available: Mapped[list[Any]] = mapped_column(default=list)
    # Base model, quantisation, rank, seq_len, batch, predicted peak memory (JSON).
    recommended_config: Mapped[dict[str, Any]] = mapped_column(default=dict)
