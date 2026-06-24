"""Circuit Breaker untuk OHLCV data providers.

Melindungi bot dari provider yang tidak responsif dengan cara:
1. Track consecutive failures per provider
2. Jika failures >= threshold: "open" circuit → skip provider
3. Setelah cooldown: "half-open" → coba lagi
4. Jika sukses: "close" circuit → kembali normal

States:
    CLOSED   → normal, request diproses
    OPEN     → provider down, request di-reject langsung (fast fail)
    HALF_OPEN → mencoba recovery, satu request test diizinkan

Providers yang didukung: geckoterminal, dexscreener, binance
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class CircuitState(str, Enum):
    CLOSED = "closed"       # Normal — request berjalan
    OPEN = "open"           # Gagal — request di-block langsung
    HALF_OPEN = "half_open" # Recovery — satu request test diizinkan


@dataclass
class CircuitBreaker:
    """Circuit breaker untuk satu provider.

    Args:
        name: nama provider (untuk logging)
        failure_threshold: consecutive failures sebelum OPEN
        success_threshold: consecutive successes untuk CLOSE dari HALF_OPEN
        cooldown_seconds: waktu tunggu sebelum HALF_OPEN dari OPEN
        on_state_change: callback(name, old_state, new_state)
    """

    name: str
    failure_threshold: int = 3
    success_threshold: int = 2
    cooldown_seconds: float = 120.0  # 2 menit default
    on_state_change: Optional[Callable] = None

    # State internal
    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _consecutive_failures: int = field(default=0, init=False)
    _consecutive_successes: int = field(default=0, init=False)
    _opened_at: float = field(default=0.0, init=False)
    _total_requests: int = field(default=0, init=False)
    _total_failures: int = field(default=0, init=False)
    _total_blocked: int = field(default=0, init=False)

    @property
    def state(self) -> CircuitState:
        return self._state

    @property
    def is_available(self) -> bool:
        """True jika provider bisa dipakai (CLOSED atau HALF_OPEN)."""
        if self._state == CircuitState.CLOSED:
            return True
        if self._state == CircuitState.OPEN:
            # Cek apakah sudah waktunya HALF_OPEN
            elapsed = time.monotonic() - self._opened_at
            if elapsed >= self.cooldown_seconds:
                self._transition(CircuitState.HALF_OPEN)
                return True
            return False
        if self._state == CircuitState.HALF_OPEN:
            return True
        return False

    def record_success(self) -> None:
        """Catat request yang berhasil."""
        self._total_requests += 1
        self._consecutive_failures = 0
        self._consecutive_successes += 1

        if self._state == CircuitState.HALF_OPEN:
            if self._consecutive_successes >= self.success_threshold:
                self._transition(CircuitState.CLOSED)

    def record_failure(self) -> None:
        """Catat request yang gagal."""
        self._total_requests += 1
        self._total_failures += 1
        self._consecutive_failures += 1
        self._consecutive_successes = 0

        if self._state in (CircuitState.CLOSED, CircuitState.HALF_OPEN):
            if self._consecutive_failures >= self.failure_threshold:
                self._transition(CircuitState.OPEN)

    def record_blocked(self) -> None:
        """Catat request yang di-block (circuit OPEN)."""
        self._total_blocked += 1

    def _transition(self, new_state: CircuitState) -> None:
        """Pindah ke state baru."""
        old_state = self._state
        self._state = new_state

        if new_state == CircuitState.OPEN:
            self._opened_at = time.monotonic()
            self._consecutive_successes = 0
            logger.warning(
                "Circuit OPEN: %s (failures=%d, cooldown=%ds)",
                self.name,
                self._consecutive_failures,
                int(self.cooldown_seconds),
            )
        elif new_state == CircuitState.HALF_OPEN:
            logger.info("Circuit HALF-OPEN: %s — testing recovery", self.name)
        elif new_state == CircuitState.CLOSED:
            self._consecutive_failures = 0
            logger.info("Circuit CLOSED: %s — recovered ✓", self.name)

        if self.on_state_change and old_state != new_state:
            try:
                self.on_state_change(self.name, old_state.value, new_state.value)
            except Exception:
                pass

    def status(self) -> dict:
        """Return status dict untuk reporting."""
        elapsed_open = (
            time.monotonic() - self._opened_at
            if self._state in (CircuitState.OPEN, CircuitState.HALF_OPEN)
            else 0.0
        )
        cooldown_remaining = max(0.0, self.cooldown_seconds - elapsed_open)
        return {
            "name": self.name,
            "state": self._state.value,
            "consecutive_failures": self._consecutive_failures,
            "consecutive_successes": self._consecutive_successes,
            "total_requests": self._total_requests,
            "total_failures": self._total_failures,
            "total_blocked": self._total_blocked,
            "cooldown_remaining_s": round(cooldown_remaining, 0),
            "failure_rate": (
                self._total_failures / self._total_requests
                if self._total_requests > 0 else 0.0
            ),
        }


class OHLCVProviderCircuitManager:
    """Mengelola circuit breakers untuk semua OHLCV providers.

    Provides fallback logic: jika provider utama OPEN,
    otomatis coba provider berikutnya.

    Usage:
        mgr = OHLCVProviderCircuitManager(primary="binance")
        if mgr.is_available("binance"):
            try:
                data = fetch_binance(...)
                mgr.record_success("binance")
            except Exception:
                mgr.record_failure("binance")
                # Coba fallback
                next_provider = mgr.get_available_provider()
    """

    # Urutan priority fallback
    PROVIDER_PRIORITY: List[str] = ["binance", "geckoterminal", "dexscreener"]

    def __init__(
        self,
        primary: str = "binance",
        failure_threshold: int = 3,
        cooldown_seconds: float = 120.0,
        on_state_change: Optional[Callable] = None,
    ):
        self.primary = primary
        self._breakers: Dict[str, CircuitBreaker] = {}

        for name in self.PROVIDER_PRIORITY:
            self._breakers[name] = CircuitBreaker(
                name=name,
                failure_threshold=failure_threshold,
                cooldown_seconds=cooldown_seconds,
                on_state_change=on_state_change,
            )

        logger.info(
            "OHLCVProviderCircuitManager: primary=%s, providers=%s",
            primary,
            list(self._breakers.keys()),
        )

    def is_available(self, provider: str) -> bool:
        """Cek apakah provider tersedia (circuit tidak OPEN)."""
        cb = self._breakers.get(provider)
        if cb is None:
            return True  # Unknown provider — biarkan pass
        available = cb.is_available
        if not available:
            cb.record_blocked()
        return available

    def record_success(self, provider: str) -> None:
        """Catat request berhasil untuk provider."""
        cb = self._breakers.get(provider)
        if cb:
            cb.record_success()

    def record_failure(self, provider: str) -> None:
        """Catat request gagal untuk provider."""
        cb = self._breakers.get(provider)
        if cb:
            cb.record_failure()

    def get_available_provider(self) -> Optional[str]:
        """Return provider pertama yang tersedia, mulai dari primary.

        Return None jika semua providers OPEN (sangat tidak mungkin tapi bisa).
        """
        # Susun list: primary dulu, lalu fallbacks
        ordered = [self.primary] + [
            p for p in self.PROVIDER_PRIORITY if p != self.primary
        ]
        for name in ordered:
            if self.is_available(name):
                return name
        return None

    def status_report(self) -> str:
        """Ringkasan status semua providers."""
        lines = ["OHLCV Provider Circuit Breakers:"]
        for name, cb in self._breakers.items():
            s = cb.status()
            primary_tag = " (PRIMARY)" if name == self.primary else ""
            state_icon = {
                "closed": "✅",
                "open": "❌",
                "half_open": "⚠️",
            }.get(s["state"], "?")
            lines.append(
                f"  {state_icon} {name}{primary_tag}: {s['state'].upper()}"
                f" | fails={s['consecutive_failures']}"
                f" | total={s['total_requests']}"
                f" | blocked={s['total_blocked']}"
            )
            if s["state"] == "open":
                lines.append(
                    f"     Recovery dalam: {s['cooldown_remaining_s']:.0f}s"
                )
        return "\n".join(lines)

    def all_statuses(self) -> List[dict]:
        """Return list status semua providers."""
        return [cb.status() for cb in self._breakers.values()]


# Singleton global
_global_ohlcv_manager: Optional[OHLCVProviderCircuitManager] = None


def get_ohlcv_manager() -> Optional[OHLCVProviderCircuitManager]:
    return _global_ohlcv_manager


def init_ohlcv_manager(
    primary: str = "binance",
    failure_threshold: int = 3,
    cooldown_seconds: float = 120.0,
    on_state_change: Optional[Callable] = None,
) -> OHLCVProviderCircuitManager:
    """Inisialisasi singleton circuit manager. Panggil saat startup."""
    global _global_ohlcv_manager
    _global_ohlcv_manager = OHLCVProviderCircuitManager(
        primary=primary,
        failure_threshold=failure_threshold,
        cooldown_seconds=cooldown_seconds,
        on_state_change=on_state_change,
    )
    return _global_ohlcv_manager
