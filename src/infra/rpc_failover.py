"""RPC Failover Manager untuk Base Mainnet.

Secara otomatis berpindah ke RPC fallback jika primary RPC gagal,
dan kembali ke primary setelah cooldown period.

Konfigurasi di .env:
    RPC_HTTP_URL=https://base-mainnet.g.alchemy.com/v2/YOUR_KEY       # primary
    RPC_HTTP_FALLBACK_URLS=https://mainnet.base.org,https://base.llamarpc.com
    RPC_FAILOVER_ERROR_THRESHOLD=3     # gagal berturut-turut sebelum switch
    RPC_FAILOVER_COOLDOWN_MINUTES=5    # menit sebelum coba kembali ke primary
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional

logger = logging.getLogger(__name__)

# Public fallback RPCs untuk Base Mainnet (tanpa API key, rate-limited)
_DEFAULT_FALLBACK_RPCS = [
    "https://mainnet.base.org",
    "https://base.llamarpc.com",
    "https://base-rpc.publicnode.com",
]


@dataclass
class RPCEndpoint:
    """Satu RPC endpoint dengan tracking health-nya."""

    url: str
    is_primary: bool = False
    consecutive_failures: int = 0
    last_failure_ts: float = 0.0
    last_success_ts: float = 0.0
    total_requests: int = 0
    total_failures: int = 0
    avg_latency_ms: float = 0.0
    _latency_samples: List[float] = field(default_factory=list)

    @property
    def failure_rate(self) -> float:
        """Persentase request yang gagal."""
        if self.total_requests == 0:
            return 0.0
        return self.total_failures / self.total_requests

    @property
    def display_url(self) -> str:
        """URL yang aman ditampilkan (tanpa API key)."""
        parts = self.url.split("/")
        if len(parts) > 5:
            parts[-1] = "***"
        return "/".join(parts)

    def record_success(self, latency_ms: float) -> None:
        self.consecutive_failures = 0
        self.last_success_ts = time.monotonic()
        self.total_requests += 1
        self._latency_samples.append(latency_ms)
        if len(self._latency_samples) > 20:
            self._latency_samples = self._latency_samples[-20:]
        self.avg_latency_ms = sum(self._latency_samples) / len(self._latency_samples)

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        self.last_failure_ts = time.monotonic()
        self.total_requests += 1
        self.total_failures += 1


class RPCFailoverManager:
    """Manager yang mengelola failover antar RPC endpoints.

    Usage:
        manager = RPCFailoverManager.from_settings(settings)
        url = manager.current_url          # selalu return URL aktif
        manager.record_success(latency)    # panggil setelah request sukses
        manager.record_failure()           # panggil setelah request gagal
    """

    def __init__(
        self,
        primary_url: str,
        fallback_urls: Optional[List[str]] = None,
        error_threshold: int = 3,
        cooldown_minutes: float = 5.0,
        on_failover=None,  # callback(old_url, new_url) opsional
    ):
        self.error_threshold = error_threshold
        self.cooldown_seconds = cooldown_minutes * 60.0
        self.on_failover = on_failover

        # Build endpoint list: primary + fallbacks
        self._endpoints: List[RPCEndpoint] = [
            RPCEndpoint(url=primary_url, is_primary=True)
        ]
        for url in (fallback_urls or _DEFAULT_FALLBACK_RPCS):
            if url and url != primary_url:
                self._endpoints.append(RPCEndpoint(url=url, is_primary=False))

        self._current_idx: int = 0
        self._last_primary_check_ts: float = 0.0

        logger.info(
            "RPCFailoverManager: %d endpoints (primary: %s, fallbacks: %d)",
            len(self._endpoints),
            self._endpoints[0].display_url,
            len(self._endpoints) - 1,
        )

    @classmethod
    def from_settings(cls, settings) -> "RPCFailoverManager":
        """Buat manager dari Settings object."""
        primary = getattr(settings, "rpc_http_url", "")
        if not primary:
            raise ValueError("RPC_HTTP_URL tidak dikonfigurasi")

        # Fallback URLs dari settings (comma-separated string)
        fallback_raw = getattr(settings, "rpc_http_fallback_urls", "") or ""
        fallbacks = [u.strip() for u in fallback_raw.split(",") if u.strip()]

        error_threshold = int(getattr(settings, "rpc_failover_error_threshold", 3))
        cooldown = float(getattr(settings, "rpc_failover_cooldown_minutes", 5.0))

        return cls(
            primary_url=primary,
            fallback_urls=fallbacks or None,
            error_threshold=error_threshold,
            cooldown_minutes=cooldown,
        )

    @property
    def current_endpoint(self) -> RPCEndpoint:
        return self._endpoints[self._current_idx]

    @property
    def current_url(self) -> str:
        """URL RPC yang sedang aktif digunakan."""
        # Cek apakah sudah waktunya kembali ke primary
        self._try_restore_primary()
        return self._endpoints[self._current_idx].url

    def record_success(self, latency_ms: float = 0.0) -> None:
        """Catat request yang berhasil ke endpoint saat ini."""
        self.current_endpoint.record_success(latency_ms)

    def record_failure(self) -> None:
        """Catat request yang gagal dan trigger failover jika perlu."""
        ep = self.current_endpoint
        ep.record_failure()

        if ep.consecutive_failures >= self.error_threshold:
            self._failover()

    def _failover(self) -> None:
        """Switch ke endpoint berikutnya."""
        old_ep = self._endpoints[self._current_idx]
        next_idx = (self._current_idx + 1) % len(self._endpoints)

        if next_idx == self._current_idx:
            logger.error("Tidak ada fallback RPC tersedia — tetap di endpoint saat ini")
            return

        new_ep = self._endpoints[next_idx]
        self._current_idx = next_idx

        logger.warning(
            "RPC FAILOVER: %s → %s (consecutive failures: %d)",
            old_ep.display_url,
            new_ep.display_url,
            old_ep.consecutive_failures,
        )

        if self._current_idx != 0:
            # Catat waktu saat meninggalkan primary
            self._last_primary_check_ts = time.monotonic()

        # Callback notifikasi (mis. Telegram)
        if self.on_failover:
            try:
                self.on_failover(old_ep.display_url, new_ep.display_url)
            except Exception:
                pass

    def _try_restore_primary(self) -> None:
        """Coba kembali ke primary jika cooldown sudah selesai."""
        if self._current_idx == 0:
            return  # Sudah di primary

        elapsed = time.monotonic() - self._last_primary_check_ts
        if elapsed < self.cooldown_seconds:
            return

        logger.info(
            "Cooldown selesai (%.0fs), mencoba kembali ke primary RPC: %s",
            elapsed,
            self._endpoints[0].display_url,
        )
        self._current_idx = 0
        self._last_primary_check_ts = time.monotonic()

    async def test_all_endpoints(self, timeout: float = 5.0) -> List[dict]:
        """Test semua endpoint dan kembalikan status masing-masing.

        Berguna untuk health check dan diagnostik.
        """
        results = []
        for ep in self._endpoints:
            result = await self._test_endpoint(ep, timeout)
            results.append(result)
        return results

    async def _test_endpoint(self, ep: RPCEndpoint, timeout: float) -> dict:
        """Test satu endpoint dengan eth_chainId call."""
        import aiohttp

        start = time.monotonic()
        payload = {"jsonrpc": "2.0", "method": "eth_chainId", "params": [], "id": 1}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    ep.url,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as resp:
                    latency_ms = (time.monotonic() - start) * 1000
                    if resp.status == 200:
                        data = await resp.json()
                        chain_id = int(data.get("result", "0x0"), 16)
                        ok = chain_id == 8453  # Base mainnet
                        return {
                            "url": ep.display_url,
                            "is_primary": ep.is_primary,
                            "ok": ok,
                            "latency_ms": round(latency_ms, 1),
                            "chain_id": chain_id,
                            "error": None if ok else f"Wrong chain: {chain_id}",
                        }
                    else:
                        return {
                            "url": ep.display_url,
                            "is_primary": ep.is_primary,
                            "ok": False,
                            "latency_ms": round(latency_ms, 1),
                            "chain_id": None,
                            "error": f"HTTP {resp.status}",
                        }
        except Exception as e:
            latency_ms = (time.monotonic() - start) * 1000
            return {
                "url": ep.display_url,
                "is_primary": ep.is_primary,
                "ok": False,
                "latency_ms": round(latency_ms, 1),
                "chain_id": None,
                "error": str(e),
            }

    def status_report(self) -> str:
        """Ringkasan status semua endpoints."""
        lines = ["RPC Endpoints:"]
        for i, ep in enumerate(self._endpoints):
            active = " ← ACTIVE" if i == self._current_idx else ""
            ptype = "PRIMARY" if ep.is_primary else "FALLBACK"
            lines.append(
                f"  [{ptype}] {ep.display_url}{active}"
                f" | failures={ep.consecutive_failures}"
                f" | latency={ep.avg_latency_ms:.0f}ms"
                f" | fail_rate={ep.failure_rate:.1%}"
            )
        return "\n".join(lines)


# Singleton global — dipakai oleh web3_client setelah inisialisasi
_global_manager: Optional[RPCFailoverManager] = None


def get_manager() -> Optional[RPCFailoverManager]:
    """Kembalikan singleton global manager."""
    return _global_manager


def init_manager(settings, on_failover=None) -> RPCFailoverManager:
    """Inisialisasi singleton global manager dari settings.

    Panggil ini satu kali saat startup bot.
    """
    global _global_manager
    _global_manager = RPCFailoverManager.from_settings(settings)
    if on_failover:
        _global_manager.on_failover = on_failover
    return _global_manager
