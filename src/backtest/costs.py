"""Realistic transaction cost model for Uniswap V3 on Base.

Backtest sebelumnya hanya memakai slippage flat 50 bps dan tidak
memperhitungkan biaya pool maupun gas. Modul ini memodelkan biaya yang
terjadi pada swap nyata sehingga PnL backtest tidak overstated.

Komponen biaya per swap:

- ``pool_fee_pct``: fee LP dari Uniswap V3, diturunkan dari ``Settings.pool_fee``
  yang dinyatakan dalam satuan 1e-6 (mis. 500 → 0.0005 = 0.05%).
- ``slippage_pct``: slippage realisasi yang lebih konservatif daripada
  toleransi maksimum. Default-nya separuh dari ``slippage_bps`` di config.
  Ini realistis karena slippage_bps adalah BATAS ATAS, bukan rata-rata.
- ``mev_extra_bps``: tambahan bps untuk memodelkan dampak MEV / sandwich
  saat memakai RPC publik tanpa private mempool. Default kecil tapi tidak nol.
- ``gas_usd_per_swap``: biaya gas dalam USD per swap. Pada Base yang murah,
  default-nya kecil tapi ada — di-discount dari kas setiap swap.

Asumsi penting:

- Pool fee + slippage diterapkan pada SISI YANG MENERIMA token (output).
- Buy & sell sama-sama kena biaya, jadi round-trip = 2× biaya.
- Gas dikurangi langsung dari cash/equity (bukan dari notional swap).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.config import Settings


@dataclass(frozen=True)
class CostModel:
    """Model biaya tetap untuk satu sesi backtest."""

    pool_fee_pct: float
    slippage_pct: float
    gas_usd_per_swap: float

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        realistic_slippage_ratio: float = 0.5,
        mev_extra_bps: float = 5.0,
        gas_usd_per_swap: float = 0.30,   # Naik dari 0.20 — lebih konservatif untuk Base mainnet peak
    ) -> "CostModel":
        # pool_fee di config disimpan dalam satuan 1e-6 (Uniswap V3): 500 = 0.05%.
        pool_fee = max(0.0, settings.pool_fee) / 1_000_000

        # slippage realistis = sebagian dari toleransi + extra MEV.
        slip_max = max(0.0, settings.slippage_bps) / 10_000
        slip = slip_max * realistic_slippage_ratio + mev_extra_bps / 10_000

        return cls(
            pool_fee_pct=pool_fee,
            slippage_pct=slip,
            gas_usd_per_swap=max(0.0, gas_usd_per_swap),
        )

    @classmethod
    def pessimistic(
        cls,
        settings: Settings,
        *,
        slippage_multiplier: float = 2.0,
        gas_usd_per_swap: float = 0.80,
    ) -> "CostModel":
        """Model biaya pesimistis untuk stress test.

        Pakai biaya 2× dari realistic model — berguna untuk validasi
        apakah strategi tetap positif di kondisi biaya buruk.

        Args:
            slippage_multiplier: pengali slippage vs realistic (default 2×)
            gas_usd_per_swap: gas USD per swap dalam kondisi buruk
        """
        base = cls.from_settings(settings)
        return cls(
            pool_fee_pct=base.pool_fee_pct,  # pool fee tidak bisa 2× (fixed)
            slippage_pct=base.slippage_pct * slippage_multiplier,
            gas_usd_per_swap=gas_usd_per_swap,
        )

    @classmethod
    def default(
        cls,
        *,
        pool_fee_pct: float = 0.0005,  # 0.05% (Uniswap V3 0.05% pool)
        slippage_pct: float = 0.001,   # 0.10% (realistic untuk size kecil)
        gas_usd_per_swap: float = 0.30,
    ) -> "CostModel":
        """Model biaya default tanpa Settings (berguna untuk unit test)."""
        return cls(
            pool_fee_pct=pool_fee_pct,
            slippage_pct=slippage_pct,
            gas_usd_per_swap=gas_usd_per_swap,
        )

    def summary(self) -> str:
        """Ringkasan biaya dalam format string untuk logging ke backtest output."""
        return (
            f"pool_fee={self.pool_fee_pct*100:.3f}% "
            f"slippage={self.slippage_pct*100:.3f}% "
            f"gas=${self.gas_usd_per_swap:.2f}/swap "
            f"round_trip_cost={self.total_swap_cost_pct*200:.3f}% "
            f"(buy+sell, excl gas)"
        )

    @property
    def total_swap_cost_pct(self) -> float:
        """Total biaya proporsional per satu swap (LP fee + slippage)."""
        return self.pool_fee_pct + self.slippage_pct

    def buy_eth_out(self, usdc_in: float, price: float) -> float:
        """ETH yang benar-benar diterima saat membeli dengan ``usdc_in``.

        Effective price beli = price × (1 + cost). Output ETH = usdc_in / eff.
        """
        if price <= 0 or usdc_in <= 0:
            return 0.0
        eff_price = price * (1.0 + self.total_swap_cost_pct)
        return usdc_in / eff_price

    def sell_usdc_out(self, eth_in: float, price: float) -> float:
        """USDC yang benar-benar diterima saat menjual ``eth_in``.

        Effective price jual = price × (1 − cost).
        """
        if price <= 0 or eth_in <= 0:
            return 0.0
        eff_price = price * (1.0 - self.total_swap_cost_pct)
        return eth_in * eff_price
