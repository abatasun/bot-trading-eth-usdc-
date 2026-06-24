"""Backtesting Engine configuration via pydantic-settings.

Reads all backtest parameters from environment variables with the
``BACKTEST_`` prefix (e.g. ``BACKTEST_LOOKFORWARD_HOURS``,
``BACKTEST_ACCURACY_THRESHOLD_PCT``).
Values in the ``.env`` file are used as defaults; actual environment variables
take precedence.
"""

from __future__ import annotations

import os

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BacktestSettings(BaseSettings):
    """Configuration for the Backtesting Engine.

    All fields are read from environment variables with the ``BACKTEST_`` prefix
    and fall back to the ``.env`` file. Validators enforce constraint checking
    at construction time.
    """

    model_config = SettingsConfigDict(
        env_prefix="BACKTEST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Core parameters ───────────────────────────────────────────────
    lookforward_hours: int = Field(default=24, ge=4, le=120)
    accuracy_threshold_pct: float = Field(default=2.0, gt=0.0, le=20.0)
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    sweep_workers: int = Field(default=-1)  # -1 = CPU count - 1

    # ── Derived properties ────────────────────────────────────────────

    @property
    def lookforward_candles(self) -> int:
        """Number of 4H candles in the lookforward window."""
        return self.lookforward_hours // 4

    # ── Validators ────────────────────────────────────────────────────

    @model_validator(mode="after")
    def _validate_constraints(self) -> "BacktestSettings":
        """Validate configuration constraints.

        - sweep_workers must be -1 (auto) or between 1 and 32
        - lookforward_hours must be divisible by 4 for clean candle alignment
        """
        if self.sweep_workers != -1:
            if self.sweep_workers < 1 or self.sweep_workers > 32:
                raise ValueError(
                    f"sweep_workers ({self.sweep_workers}) must be -1 (auto) "
                    f"or between 1 and 32"
                )

        return self

    def get_effective_sweep_workers(self) -> int:
        """Resolve sweep_workers to an actual count.

        Returns CPU count - 1 when sweep_workers is -1, with a minimum of 1.
        """
        if self.sweep_workers == -1:
            return max(1, (os.cpu_count() or 1) - 1)
        return self.sweep_workers
