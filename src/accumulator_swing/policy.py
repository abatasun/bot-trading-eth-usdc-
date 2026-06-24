"""Swing-accumulator policy: decide kapan distribute ETH dan kapan re-accumulate.

Filosofi
--------
Tujuan utama strategi ini adalah **menambah jumlah ETH** (ETH stacking),
bukan menumbuhkan saldo USD. Cara kerjanya:

1. Saat market euphoric / overextended → jual sebagian ETH ke USDC.
2. Saat market panic / oversold → pakai USDC untuk beli kembali ETH.
3. Karena harga jual lebih tinggi dari harga beli, jumlah ETH yang
   dipegang bertambah meskipun nilai USD-nya bisa fluktuatif.

Modul ini PURE — tidak melakukan I/O. Cocok untuk dipakai bersama
backtest engine maupun runner live tanpa duplikasi logika.

Trend filter
------------
Di bar tutup terakhir kita classify regime jangka panjang:

- ``bullish``: EMA100(4H) > EMA200(4H). Mode normal.
- ``bearish``: EMA100(4H) <= EMA200(4H). Mode hati-hati:
  - boleh tetap distribute (jual ETH) — ini malah aman karena trend turun,
  - tetapi buy size diperkecil (``swing_bearish_buy_size_mult``) atau
    diblokir total (``swing_bearish_block_buy``) untuk hindari
    "averaging down agresif" di down-trend.

Sell logic (DISTRIBUTION)
-------------------------
Semua syarat berikut harus terpenuhi pada bar 1H terakhir:

- ``RSI(1H) >= swing_sell_rsi_min`` (default 75) — overbought.
- close berada di atas Upper Bollinger Band (1H).
- Volume bar saat ini >= ``swing_sell_volume_spike`` × MA20 — euphoric volume.
- close >= EMA50(1H) × (1 + ``swing_sell_dist_ema_pct``/100) — terlalu jauh
  di atas mean.
- ``ATR spike <= swing_sell_block_atr_spike`` — kalau ATR sudah panic-spike,
  market mungkin sudah pivot turun; blokir agar tidak menjual di bottom.
- (Opsional) Bull-block: bila ``bull_block_sell=True`` dan kondisi 4H di
  strong-bull (close > EMA200(4H) × (1+min_dist) dan EMA100>EMA200),
  blokir SELL agar tidak melepas ETH di tengah rally besar. Default OFF.
- (Opsional) MTF block: bila ``mtf_block_sell_1d_parabolic=True`` dan 1D
  parabolic (close > EMA50(1D) × (1+threshold)), blokir SELL juga.
  1D candle di-resample dari ``candles_4h`` di runtime. Default OFF.
- (Opsional) BTC cross-pair block: bila ``btc_block_sell_overbought=True``
  dan BTC RSI(14) >= ``btc_overbought_rsi`` (default 75), blokir SELL.
  Membutuhkan caller pass ``btc_candles_1h`` ke ``evaluate``. Default OFF.

Eksekusi: jual ``swing_sell_tranche_pct`` (default 30%) dari saldo ETH.
Cooldown ``swing_sell_cooldown_hours`` (default 12 jam). Maksimum
``swing_sell_max_tranches`` per cycle euphoria (otomatis di-reset bila
RSI turun di bawah 50, indikator cycle sudah selesai).

Buy logic (RE-ACCUMULATION)
---------------------------
Semua syarat berikut harus terpenuhi pada bar 1H terakhir:

- ``RSI(1H) <= swing_buy_rsi_max`` (default 30) — oversold.
- close <= EMA50(1H) × (1 + ``swing_buy_dist_ema_pct``/100) — di bawah mean
  (parameter negatif, mis. -3% berarti harga -3% di bawah EMA50).
- ATR spike di rentang ``[swing_buy_atr_spike_min, swing_buy_atr_spike_max]``
  — panic terkonfirmasi tapi belum flash-crash ekstrem.
- Volume recovery >= ``swing_buy_volume_recovery`` × MA20 — buyer mulai masuk.
- (Opsional) Bullish rejection candle — konfirmasi struktur reversal.
- Trend (EMA50 > EMA200) di 1H sebagai re-accumulation gate sekunder.

Anti-FOMO: blokir buy bila harga >= EMA50 × (1 + ``swing_buy_block_above_ema_pct``/100)
(parabolic) — ini bukan panic, ini chasing.

Eksekusi: beli senilai ``swing_buy_tranche_pct`` (default 35%) dari saldo
USDC pada harga spot. Cooldown sama, max-tranches sama.

State
-----
``SwingPolicyState`` melacak counter tranche & timestamp cooldown.
Counter SELL di-reset saat RSI turun ke bawah 50 (cycle euphoric selesai).
Counter BUY di-reset saat RSI naik ke atas 50 (panic selesai).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, List, Optional

import numpy as np

from src.config import Settings
from src.indicators.technical import (
    atr,
    atr_spike_ratio,
    bollinger,
    distance_from_ma_pct,
    ema,
    is_bullish_rejection,
    rsi,
    volume_ma,
    volume_spike_ratio,
)
from src.models import Candle

if TYPE_CHECKING:
    from src.data.onchain_context import OnchainContext

logger = logging.getLogger(__name__)


class SwingAction(str, Enum):
    HOLD = "hold"
    BUY = "buy"          # re-accumulation
    SELL = "sell"        # distribution


@dataclass
class SwingDecision:
    action: SwingAction = SwingAction.HOLD
    reason: str = ""

    # Untuk BUY: jumlah USDC yang harus dipakai
    usdc_amount: float = 0.0
    # Untuk SELL: jumlah ETH yang harus dijual
    eth_amount: float = 0.0

    # Snapshot indikator untuk logging / dashboard
    meta: dict = field(default_factory=dict)


@dataclass
class SwingPolicyConfig:
    """Snapshot konfigurasi yang relevan untuk ``policy.evaluate``.

    Dibuat agar mudah di-clone (mis. saat sweep parameter di optimizer)
    tanpa harus mutasi ``Settings`` global.
    """

    # Trend filter (4H)
    ema_trend_fast: int = 100
    ema_trend_slow: int = 200
    ema_dev_ref: int = 50

    # SELL params
    sell_rsi_min: float = 65.0  # patch 2026-06-17: 75 → 65 (lebih aktif di sideways)
    sell_dist_ema_pct: float = 6.0
    sell_volume_spike: float = 1.5
    sell_bb_period: int = 20
    sell_bb_k: float = 2.0
    sell_tranche_pct: float = 0.30
    sell_max_tranches: int = 3
    sell_cooldown_hours: float = 12.0
    sell_block_atr_spike: float = 2.5

    # BUY params
    buy_rsi_max: float = 35.0
    buy_dist_ema_pct: float = -3.0
    buy_atr_spike_min: float = 1.0
    buy_atr_spike_max: float = 4.5
    buy_volume_recovery: float = 0.9
    buy_require_rejection: bool = False
    buy_tranche_pct: float = 0.35
    buy_max_tranches: int = 3
    buy_cooldown_hours: float = 12.0
    # Anti-FOMO
    buy_block_above_ema_pct: float = 8.0

    # Shallow re-entry tier (lebih longgar, hanya aktif setelah pernah sell)
    enable_shallow_buy: bool = True
    shallow_rsi_max: float = 42.0
    shallow_dist_ema_pct: float = -1.0
    shallow_volume_min: float = 0.8
    shallow_tranche_pct: float = 0.20
    shallow_max_tranches: int = 4
    shallow_cooldown_hours: float = 18.0
    shallow_min_usdc_pct: float = 0.15

    # Risk
    max_trades_per_day: int = 8
    emergency_dd_pct: float = 15.0
    min_trade_usd: float = 50.0
    min_trade_eth: float = 0.005

    # Bearish throttle
    bearish_buy_size_mult: float = 0.4
    bearish_block_buy: bool = False

    # Bull-mode SELL block (anti-FOMO-out)
    bull_block_sell: bool = False
    bull_min_dist_ema200_pct: float = 5.0

    # MTF (multi-timeframe) confirmation: block SELL kalau 1D parabolic.
    # 1D candle di-resample dari input candles_4h saat evaluate dipanggil.
    # Threshold = close 1D > EMA50 1D × (1 + mtf_block_sell_1d_parabolic_pct/100)
    mtf_block_sell_1d_parabolic: bool = False
    mtf_block_sell_1d_parabolic_pct: float = 10.0

    # BTC cross-pair: block SELL ETH saat BTC RSI overbought
    # (BTC biasanya extend setelah RSI tinggi sebelum reversal).
    # Membutuhkan caller pass btc_candles_1h ke evaluate().
    btc_block_sell_overbought: bool = False
    btc_overbought_rsi: float = 70.0       # threshold (sweet spot 70 di walk-forward)
    btc_timeframe: str = "4h"              # "1h" atau "4h" (4H lebih konsisten)

    # Disable ema_gate (EMA50 1H > EMA200 1H) before BUY.
    # Walk-forward 4y: filter terlalu konservatif, miss bottom > save downside.
    # Default False = filter aktif (backward compat). True = bypass.
    buy_disable_ema_gate: bool = True

    # ── On-chain data integration ─────────────────────────────────────
    # Enable on-chain signals (whale, liquidity, price) jika OnchainContext
    # di-pass ke evaluate(). Default True = pakai jika tersedia.
    onchain_enabled: bool = True
    # Block trade jika liquidity terlalu tipis
    onchain_block_thin_liquidity: bool = True
    # Whale sentiment threshold: boost BUY jika whale bullish > threshold
    onchain_whale_boost_buy_threshold: float = 0.3
    # Whale sentiment threshold: boost SELL jika whale bearish < -threshold
    onchain_whale_boost_sell_threshold: float = -0.3
    # Price deviation threshold (%) untuk alert/block
    onchain_price_deviation_block_pct: float = 1.0
    # Minimum on-chain bullish score untuk allow BUY (anti-FOMO on-chain)
    onchain_min_bullish_for_buy: float = -0.5

    # ── Bottom detector integration ───────────────────────────────────
    # Jika bottom_score di-pass ke evaluate() dan > threshold, relax RSI
    # requirement agar bot bisa beli lebih awal saat bottom terdeteksi.
    bottom_boost_enabled: bool = True
    bottom_boost_threshold: float = 0.3  # score >= 0.3 = bottom signal aktif
    bottom_rsi_relaxed: float = 35.0  # relax RSI dari 28 ke 35 saat bottom detected

    # General indicator
    rsi_period: int = 14
    atr_period: int = 14

    @classmethod
    def from_settings(cls, s: Settings) -> "SwingPolicyConfig":
        return cls(
            ema_trend_fast=s.swing_ema_trend_fast,
            ema_trend_slow=s.swing_ema_trend_slow,
            ema_dev_ref=s.swing_ema_dev_ref,
            sell_rsi_min=s.swing_sell_rsi_min,
            sell_dist_ema_pct=s.swing_sell_dist_ema_pct,
            sell_volume_spike=s.swing_sell_volume_spike,
            sell_bb_period=s.swing_sell_bb_period,
            sell_bb_k=s.swing_sell_bb_k,
            sell_tranche_pct=s.swing_sell_tranche_pct,
            sell_max_tranches=s.swing_sell_max_tranches,
            sell_cooldown_hours=s.swing_sell_cooldown_hours,
            sell_block_atr_spike=s.swing_sell_block_atr_spike,
            buy_rsi_max=s.swing_buy_rsi_max,
            buy_dist_ema_pct=s.swing_buy_dist_ema_pct,
            buy_atr_spike_min=s.swing_buy_atr_spike_min,
            buy_atr_spike_max=s.swing_buy_atr_spike_max,
            buy_volume_recovery=s.swing_buy_volume_recovery,
            buy_require_rejection=s.swing_buy_require_rejection,
            buy_tranche_pct=s.swing_buy_tranche_pct,
            buy_max_tranches=s.swing_buy_max_tranches,
            buy_cooldown_hours=s.swing_buy_cooldown_hours,
            buy_block_above_ema_pct=s.swing_buy_block_above_ema_pct,
            enable_shallow_buy=s.swing_enable_shallow_buy,
            shallow_rsi_max=s.swing_shallow_rsi_max,
            shallow_dist_ema_pct=s.swing_shallow_dist_ema_pct,
            shallow_volume_min=s.swing_shallow_volume_min,
            shallow_tranche_pct=s.swing_shallow_tranche_pct,
            shallow_max_tranches=s.swing_shallow_max_tranches,
            shallow_cooldown_hours=s.swing_shallow_cooldown_hours,
            shallow_min_usdc_pct=s.swing_shallow_min_usdc_pct,
            max_trades_per_day=s.swing_max_trades_per_day,
            emergency_dd_pct=s.swing_emergency_dd_pct,
            min_trade_usd=s.swing_min_trade_usd,
            min_trade_eth=s.swing_min_trade_eth,
            bearish_buy_size_mult=s.swing_bearish_buy_size_mult,
            bearish_block_buy=s.swing_bearish_block_buy,
            bull_block_sell=s.swing_bull_block_sell,
            bull_min_dist_ema200_pct=s.swing_bull_min_dist_ema200_pct,
            mtf_block_sell_1d_parabolic=s.swing_mtf_block_sell_1d_parabolic,
            mtf_block_sell_1d_parabolic_pct=s.swing_mtf_block_sell_1d_parabolic_pct,
            btc_block_sell_overbought=s.swing_btc_block_sell_overbought,
            btc_overbought_rsi=s.swing_btc_overbought_rsi,
            btc_timeframe=s.swing_btc_timeframe,
            buy_disable_ema_gate=s.swing_buy_disable_ema_gate,
            rsi_period=s.rsi_period,
            atr_period=14,
        )


@dataclass
class SwingPolicyState:
    """State runtime untuk swing policy.

    Persistensi untuk runner live: cooldown survive restart, tranche
    counter tidak di-reset diam-diam, dan emergency-stop tetap berlaku.
    """

    last_sell_ts: Optional[int] = None
    last_buy_ts: Optional[int] = None
    last_shallow_buy_ts: Optional[int] = None
    sell_tranches_used: int = 0
    buy_tranches_used: int = 0
    shallow_tranches_used: int = 0
    last_rsi: Optional[float] = None  # untuk deteksi cycle reset

    # Tracking emergency stop
    equity_peak_usd: float = 0.0
    emergency_stopped: bool = False
    emergency_reason: str = ""

    # Daily trade counter (kunci = tanggal UTC YYYY-MM-DD)
    trade_count_by_day: dict = field(default_factory=dict)

    # AUDIT-FIX: realized daily PnL tracking (reset at 00:00 UTC)
    daily_pnl_usdc: float = 0.0
    last_pnl_reset_date: str = ""  # ISO date "YYYY-MM-DD" of last reset

    def trades_today(self, now_ts: int) -> int:
        key = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        return int(self.trade_count_by_day.get(key, 0))

    def register_trade(self, now_ts: int) -> None:
        key = datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        self.trade_count_by_day[key] = int(self.trade_count_by_day.get(key, 0)) + 1
        # Garbage-collect kunci lama (>30 hari) agar dict tidak tumbuh tak terbatas
        cutoff_ts = now_ts - 30 * 24 * 3600
        cutoff_key = datetime.fromtimestamp(cutoff_ts, tz=timezone.utc).strftime("%Y-%m-%d")
        for k in list(self.trade_count_by_day.keys()):
            if k < cutoff_key:
                del self.trade_count_by_day[k]


def _hours_since(now_ts: int, prev_ts: Optional[int]) -> float:
    if prev_ts is None:
        return float("inf")
    return (now_ts - prev_ts) / 3600.0


def _trend_filter(
    candles_4h: List[Candle], cfg: SwingPolicyConfig
) -> tuple[Optional[bool], Optional[float], Optional[float]]:
    """Return (is_bullish, ema_fast_val, ema_slow_val).

    is_bullish=None bila data belum cukup.
    """
    need = cfg.ema_trend_slow + 5
    if len(candles_4h) < need:
        return None, None, None
    closes = np.array([c.close for c in candles_4h[:-1]], dtype=float)  # exclude in-flight
    if len(closes) < need:
        return None, None, None
    e_fast = ema(closes, cfg.ema_trend_fast)
    e_slow = ema(closes, cfg.ema_trend_slow)
    f, s = float(e_fast[-1]), float(e_slow[-1])
    if np.isnan(f) or np.isnan(s):
        return None, None, None
    return f > s, f, s


def _strong_bull_4h(
    candles_4h: List[Candle], cfg: SwingPolicyConfig
) -> bool:
    """True jika kondisi 4H = strong-bull, dipakai untuk blok SELL.

    Strong-bull = (close 4H > EMA200 4H × (1 + cfg.bull_min_dist_ema200_pct/100))
                AND (EMA100 4H > EMA200 4H).

    Slope check tidak dipakai — sweep walk-forward menunjukkan tidak signifikan
    karena alignment EMA100>EMA200 sudah implicit cover slope direction.
    """
    need = cfg.ema_trend_slow + 5
    if len(candles_4h) < need:
        return False
    closes = np.array([c.close for c in candles_4h[:-1]], dtype=float)
    if len(closes) < need:
        return False
    e_fast = ema(closes, cfg.ema_trend_fast)
    e_slow = ema(closes, cfg.ema_trend_slow)
    f, s = float(e_fast[-1]), float(e_slow[-1])
    if np.isnan(f) or np.isnan(s):
        return False
    last_close = float(closes[-1])
    cond_above = last_close > s * (1 + cfg.bull_min_dist_ema200_pct / 100.0)
    cond_align = f > s
    return cond_above and cond_align


def _resample_4h_to_1d(candles_4h: List[Candle]) -> List[Candle]:
    """Resample 4H candles ke 1D (group by UTC day).

    Buang in-flight 4H bar terakhir (caller belum pasti tutup) untuk
    konsistensi dengan logic indikator lain di evaluate().
    """
    if len(candles_4h) < 2:
        return []
    closed = candles_4h[:-1]  # exclude in-flight
    daily: List[Candle] = []
    bucket: List[Candle] = []
    last_day: Optional[int] = None
    for c in closed:
        day = c.ts // 86400
        if last_day is None:
            last_day = day
        if day != last_day and bucket:
            daily.append(Candle(
                ts=bucket[0].ts,
                open=bucket[0].open,
                high=max(b.high for b in bucket),
                low=min(b.low for b in bucket),
                close=bucket[-1].close,
                volume=sum(b.volume for b in bucket),
            ))
            bucket = []
            last_day = day
        bucket.append(c)
    if bucket:
        daily.append(Candle(
            ts=bucket[0].ts,
            open=bucket[0].open,
            high=max(b.high for b in bucket),
            low=min(b.low for b in bucket),
            close=bucket[-1].close,
            volume=sum(b.volume for b in bucket),
        ))
    return daily


def _is_1d_parabolic(
    candles_4h: List[Candle], cfg: SwingPolicyConfig,
    *, ema_period: int = 50,
) -> bool:
    """True jika 1D close > EMA50 1D × (1 + cfg.mtf_block_sell_1d_parabolic_pct/100).

    1D candle di-resample dari candles_4h. Butuh minimal ema_period+5 daily bar
    (sekitar 55 hari = ~330 bar 4H) sebelum return True valid.
    """
    daily = _resample_4h_to_1d(candles_4h)
    if len(daily) < ema_period + 5:
        return False
    closes = np.array([c.close for c in daily], dtype=float)
    e = ema(closes, ema_period)
    last_close = float(closes[-1])
    last_ema = float(e[-1])
    if np.isnan(last_ema) or last_ema <= 0:
        return False
    threshold = last_ema * (1 + cfg.mtf_block_sell_1d_parabolic_pct / 100.0)
    return last_close > threshold


def _is_btc_overbought(
    btc_candles_1h: Optional[List[Candle]], cfg: SwingPolicyConfig,
    *, rsi_period: int = 14,
) -> bool:
    """True jika BTC RSI(14) >= cfg.btc_overbought_rsi.

    Caller harus pass BTC 1H candles. Return False jika data tidak cukup
    atau btc_candles_1h None.
    """
    if not btc_candles_1h or len(btc_candles_1h) < rsi_period * 2 + 5:
        return False
    closes = np.array([c.close for c in btc_candles_1h], dtype=float)
    r = rsi(closes, rsi_period)
    last_rsi = float(r[-1])
    if np.isnan(last_rsi):
        return False
    return last_rsi >= cfg.btc_overbought_rsi


def evaluate(
    candles_1h: List[Candle],
    candles_4h: List[Candle],
    state: SwingPolicyState,
    cfg: SwingPolicyConfig,
    *,
    eth_balance: float,
    usdc_balance: float,
    equity_usd: float,
    btc_candles_1h: Optional[List[Candle]] = None,
    onchain_context: Optional["OnchainContext"] = None,
    bottom_score: Optional[float] = None,
) -> SwingDecision:
    """Hitung sinyal swing-accumulator pada bar 1H terakhir.

    Logic dijalankan pada bar yang SUDAH TUTUP (bar terakhir bisa
    in-flight, jadi kita exclude saat hitung indikator).

    ``btc_candles_1h`` (opsional): BTC 1H candles untuk cross-pair signals.
    Hanya dipakai bila cfg.btc_block_sell_overbought=True. Caller (runner
    atau backtest) bertanggung jawab fetch dan pass — untuk testing dapat
    di-pass None untuk skip BTC checks.

    ``onchain_context`` (opsional): On-chain data (whale, price, liquidity).
    Dipakai untuk:
    - Block trade jika liquidity terlalu tipis (execution_safe=False)
    - Boost/reduce confidence berdasarkan whale sentiment
    - Alert jika on-chain price deviasi signifikan dari CEX
    Caller (runner) bertanggung jawab fetch via OnchainAggregator.
    """

    # ── Emergency stop checks ──────────────────────────────────────────
    if equity_usd > state.equity_peak_usd:
        state.equity_peak_usd = equity_usd
    if state.equity_peak_usd > 0 and not state.emergency_stopped:
        dd = (state.equity_peak_usd - equity_usd) / state.equity_peak_usd * 100.0
        if dd >= cfg.emergency_dd_pct:
            state.emergency_stopped = True
            state.emergency_reason = (
                f"equity drawdown {dd:.1f}% >= {cfg.emergency_dd_pct:.1f}%"
            )
    if state.emergency_stopped:
        return SwingDecision(
            action=SwingAction.HOLD,
            reason=f"emergency_stop: {state.emergency_reason}",
            meta={"emergency_stopped": True},
        )

    # ── Validasi data minimum ─────────────────────────────────────────
    if len(candles_1h) < max(cfg.sell_bb_period, 50, cfg.rsi_period * 2) + 5:
        return SwingDecision(reason="insufficient 1H history")

    # ── On-chain safety checks ────────────────────────────────────────
    _onchain_meta: dict = {}
    if onchain_context and cfg.onchain_enabled and onchain_context.is_available:
        _onchain_meta = onchain_context.to_features()

        # Block ALL trades jika liquidity terlalu tipis (slippage risk)
        if cfg.onchain_block_thin_liquidity and not onchain_context.execution_safe:
            return SwingDecision(
                reason="onchain_block: thin liquidity (execution unsafe)",
                meta={"onchain": _onchain_meta, "blocked_by": "thin_liquidity"},
            )

        # Block ALL trades jika price deviation terlalu besar (potential manipulation)
        if abs(onchain_context.price.deviation_pct) > cfg.onchain_price_deviation_block_pct:
            return SwingDecision(
                reason=f"onchain_block: price deviation {onchain_context.price.deviation_pct:.2f}% "
                       f"> {cfg.onchain_price_deviation_block_pct:.1f}%",
                meta={"onchain": _onchain_meta, "blocked_by": "price_deviation"},
            )

    # ── Top detector shared state check ───────────────────────────────
    # Read top detector warnings and react: block BUY or force SELL.
    # Uses try/except so bot never crashes if state file is missing.
    _top_swing_action: str = "normal"
    _bottom_swing_action: str = "normal"
    _bottom_buy_boost: float = 1.0
    try:
        from src.top_detector.shared_state import get_swing_action, is_state_stale

        _top_swing_action = get_swing_action("ETH")

        if is_state_stale(max_age_minutes=30):
            logger.warning(
                "Top detector state is stale (>30 min old) — "
                "detector may be offline. Proceeding without top filter."
            )
            _top_swing_action = "normal"  # Don't block on stale data

        if _top_swing_action == "close_all":
            # Force SELL signal — close all longs
            if eth_balance > cfg.min_trade_eth:
                sell_eth = eth_balance * cfg.sell_tranche_pct
                logger.info(
                    "Top detector: close_all — forcing SELL (ETH score at critical level)"
                )
                return SwingDecision(
                    action=SwingAction.SELL,
                    reason="top_detector_close_all: critical top signal, closing longs",
                    eth_amount=sell_eth,
                    # Patch 2026-06-24: include ts so commit() records last_sell_ts
                    # and the sell cooldown applies to forced sells too.
                    # Without ts, commit sets last_sell_ts=None -> next tick cooldown
                    # is treated as inf -> rapid back-to-back forced sells.
                    meta={"top_detector_action": "close_all", "ts": last_ts},
                )

        if _top_swing_action == "take_profit":
            # Force SELL signal — take profit
            if eth_balance > cfg.min_trade_eth:
                sell_eth = eth_balance * cfg.sell_tranche_pct
                logger.info(
                    "Top detector: take_profit — forcing SELL (ETH score at warning level)"
                )
                return SwingDecision(
                    action=SwingAction.SELL,
                    reason="top_detector_take_profit: warning top signal, taking profit",
                    eth_amount=sell_eth,
                    meta={"top_detector_action": "take_profit", "ts": last_ts},
                )

    except Exception as e:
        logger.debug("Top detector shared state unavailable: %s", e)

    # ── Bottom detector shared state check ────────────────────────────
    # Read bottom detector signals and BOOST buy size when bottom detected.
    # Bottom detector never blocks or triggers — only boosts existing buys.
    try:
        from src.bottom_detector.shared_state import (
            get_swing_action as get_bottom_swing_action,
            is_state_stale as is_bottom_state_stale,
        )

        _bottom_swing_action = get_bottom_swing_action("ETH")

        if is_bottom_state_stale(max_age_minutes=30):
            logger.debug(
                "Bottom detector state is stale (>30 min old) — ignoring boost."
            )
            _bottom_swing_action = "normal"

        if _bottom_swing_action == "aggressive_buy":
            _bottom_buy_boost = 1.5
            logger.info(
                "Bottom detector: aggressive_buy — buy size boosted +50%%"
            )
        elif _bottom_swing_action == "increase_buy_size":
            _bottom_buy_boost = 1.25
            logger.info(
                "Bottom detector: increase_buy_size — buy size boosted +25%%"
            )
        elif _bottom_swing_action == "allow_buy":
            _bottom_buy_boost = 1.0  # No boost, just confirms buy is OK
            logger.debug("Bottom detector: allow_buy — no size change")

    except Exception as e:
        logger.debug("Bottom detector shared state unavailable: %s", e)

    # Buang bar in-flight di 1H (yang terakhir mungkin belum tutup)
    c1 = candles_1h[:-1] if len(candles_1h) > 2 else candles_1h
    last_ts = c1[-1].ts

    # Kosong-kah saldo? tetap evaluasi (sinyal bisa direkomendasi tapi
    # eksekusi 0 — useful untuk dashboard / logging).
    o = np.array([c.open for c in c1], dtype=float)
    h = np.array([c.high for c in c1], dtype=float)
    lo = np.array([c.low for c in c1], dtype=float)
    cl = np.array([c.close for c in c1], dtype=float)
    vol = np.array([c.volume for c in c1], dtype=float)

    # Indikator
    e50_arr = ema(cl, cfg.ema_dev_ref)
    e200_arr = ema(cl, 200) if len(cl) >= 205 else np.full_like(cl, np.nan)
    r_arr = rsi(cl, cfg.rsi_period)
    a_arr = atr(h, lo, cl, cfg.atr_period)
    a_spike_arr = atr_spike_ratio(a_arr, period=20)
    bb_lo, bb_mid, bb_up = bollinger(cl, cfg.sell_bb_period, cfg.sell_bb_k)
    v_ma = volume_ma(vol, 20)
    v_spike_arr = volume_spike_ratio(vol, 20)
    dist_arr = distance_from_ma_pct(cl, e50_arr)
    rejection_arr = is_bullish_rejection(o, h, lo, cl)

    i = -1
    last_close = float(cl[i])
    rsi_val = float(r_arr[i]) if not np.isnan(r_arr[i]) else None
    atr_val = float(a_arr[i]) if not np.isnan(a_arr[i]) else None
    atr_spike = float(a_spike_arr[i]) if not np.isnan(a_spike_arr[i]) else None
    vol_spike = float(v_spike_arr[i]) if not np.isnan(v_spike_arr[i]) else None
    dist_ema = float(dist_arr[i]) if not np.isnan(dist_arr[i]) else None
    bb_upper_val = float(bb_up[i]) if not np.isnan(bb_up[i]) else None
    e50_val = float(e50_arr[i]) if not np.isnan(e50_arr[i]) else None
    e200_val = float(e200_arr[i]) if not np.isnan(e200_arr[i]) else None
    rejection_now = bool(rejection_arr[i])

    is_bullish_4h, e100_4h, e200_4h = _trend_filter(candles_4h, cfg)

    # ── Cycle reset: counter tranche reset ketika cycle "selesai" ─────
    # SELL counter reset bila RSI turun di bawah 50 (overheat berakhir)
    # BUY counter reset bila RSI naik di atas 50 (panic berakhir)
    if rsi_val is not None and state.last_rsi is not None:
        if state.last_rsi >= 50.0 > rsi_val and state.sell_tranches_used > 0:
            state.sell_tranches_used = 0
        if state.last_rsi <= 50.0 < rsi_val and state.buy_tranches_used > 0:
            state.buy_tranches_used = 0
        # Shallow counter reset saat RSI naik balik di atas 55 (pullback resolved)
        if state.last_rsi <= 55.0 < rsi_val and state.shallow_tranches_used > 0:
            state.shallow_tranches_used = 0
    state.last_rsi = rsi_val

    meta = {
        "ts": last_ts,
        "close": last_close,
        "rsi": rsi_val,
        "atr": atr_val,
        "atr_spike": atr_spike,
        "vol_spike": vol_spike,
        "dist_ema_pct": dist_ema,
        "bb_upper": bb_upper_val,
        "ema50": e50_val,
        "ema200_1h": e200_val,
        "ema100_4h": e100_4h,
        "ema200_4h": e200_4h,
        "trend_4h_bullish": is_bullish_4h,
        "bullish_rejection": rejection_now,
        "sell_tranches_used": state.sell_tranches_used,
        "buy_tranches_used": state.buy_tranches_used,
        "shallow_tranches_used": state.shallow_tranches_used,
    }

    # ── Daily trade limit ─────────────────────────────────────────────
    if state.trades_today(last_ts) >= cfg.max_trades_per_day:
        return SwingDecision(
            action=SwingAction.HOLD,
            reason=f"max_trades_per_day reached ({cfg.max_trades_per_day})",
            meta=meta,
        )

    # ── Coba evaluate SELL (distribution) lebih dulu ──────────────────
    if (
        eth_balance > cfg.min_trade_eth
        and rsi_val is not None
        and bb_upper_val is not None
        and vol_spike is not None
        and dist_ema is not None
        and e50_val is not None
    ):
        cooldown_ok = _hours_since(last_ts, state.last_sell_ts) >= cfg.sell_cooldown_hours
        tranche_ok = state.sell_tranches_used < cfg.sell_max_tranches
        rsi_overbought = rsi_val >= cfg.sell_rsi_min
        above_bb = last_close > bb_upper_val
        volume_eup = vol_spike >= cfg.sell_volume_spike
        far_from_ema = dist_ema >= cfg.sell_dist_ema_pct
        not_panic = atr_spike is None or atr_spike <= cfg.sell_block_atr_spike

        if (
            cooldown_ok
            and tranche_ok
            and rsi_overbought
            and above_bb
            and volume_eup
            and far_from_ema
            and not_panic
        ):
            # Bull-mode SELL block: di trend bull asli, jangan jualan ETH.
            # Konfigurasi opt-in (default OFF). Ketika aktif, blokir aksi SELL
            # walau semua kondisi euforia terpenuhi.
            if cfg.bull_block_sell and _strong_bull_4h(candles_4h, cfg):
                meta_sell = dict(meta)
                meta_sell["bull_blocked_sell"] = True
                return SwingDecision(
                    action=SwingAction.HOLD,
                    reason=(
                        f"bull_block_sell: close > EMA200(4H) × "
                        f"(1+{cfg.bull_min_dist_ema200_pct:.1f}%) and "
                        f"EMA100(4H) > EMA200(4H)"
                    ),
                    meta=meta_sell,
                )

            # MTF Block: di 1D parabolic, market masih extending — tahan ETH.
            # Konfigurasi opt-in (default OFF). Bekerja kompatibel dengan
            # bull_block_sell — keduanya bisa aktif bersamaan.
            if cfg.mtf_block_sell_1d_parabolic and _is_1d_parabolic(candles_4h, cfg):
                meta_sell = dict(meta)
                meta_sell["mtf_blocked_sell_1d_parabolic"] = True
                return SwingDecision(
                    action=SwingAction.HOLD,
                    reason=(
                        f"mtf_block_sell_1d_parabolic: 1D close > EMA50(1D) × "
                        f"(1+{cfg.mtf_block_sell_1d_parabolic_pct:.1f}%)"
                    ),
                    meta=meta_sell,
                )

            # BTC cross-pair Block: BTC overbought (RSI >= threshold) =
            # crypto market masih extending. Tahan ETH agar tidak menjual
            # di puncak yang akan extend lagi. Walk-forward 4y: +13.3pp
            # mean dan +21.4pp downside protection vs bull-block-only.
            if cfg.btc_block_sell_overbought and _is_btc_overbought(btc_candles_1h, cfg):
                meta_sell = dict(meta)
                meta_sell["btc_blocked_sell_overbought"] = True
                return SwingDecision(
                    action=SwingAction.HOLD,
                    reason=(
                        f"btc_block_sell_overbought: BTC RSI >= {cfg.btc_overbought_rsi:.0f}"
                    ),
                    meta=meta_sell,
                )

            sell_eth = eth_balance * cfg.sell_tranche_pct
            if sell_eth >= cfg.min_trade_eth:
                # On-chain whale check: jika whale sangat bullish, tahan SELL
                if (
                    onchain_context and cfg.onchain_enabled
                    and onchain_context.is_available
                    and onchain_context.whale.fetch_ok
                    and onchain_context.whale.whale_sentiment > cfg.onchain_whale_boost_buy_threshold
                ):
                    meta_oc = dict(meta)
                    meta_oc["onchain_whale_blocked_sell"] = True
                    meta_oc["whale_sentiment"] = onchain_context.whale.whale_sentiment
                    return SwingDecision(
                        action=SwingAction.HOLD,
                        reason=(
                            f"onchain_whale_block_sell: whale_sentiment "
                            f"{onchain_context.whale.whale_sentiment:.2f} > "
                            f"{cfg.onchain_whale_boost_buy_threshold:.2f} (bullish whales)"
                        ),
                        meta=meta_oc,
                    )

                meta.update({"distribution_tranche": state.sell_tranches_used + 1})
                return SwingDecision(
                    action=SwingAction.SELL,
                    reason=(
                        f"distribute_tranche_{state.sell_tranches_used + 1}: "
                        f"RSI {rsi_val:.1f}>={cfg.sell_rsi_min:.0f} "
                        f"close>upperBB ({last_close:.0f}>{bb_upper_val:.0f}) "
                        f"vol_spike {vol_spike:.2f}x "
                        f"dist_EMA50 {dist_ema:+.1f}%"
                    ),
                    eth_amount=sell_eth,
                    meta=meta,
                )

    # ── Evaluate BUY (re-accumulation) ─────────────────────────────────
    # Top detector: block BUY if swing action is "no_new_longs", "take_profit", or "close_all"
    if _top_swing_action in ("no_new_longs", "take_profit", "close_all"):
        logger.info(
            "Top detector: %s — blocking BUY (ETH top signal active)",
            _top_swing_action,
        )
        # Skip BUY evaluation entirely, fall through to HOLD
    elif (
        usdc_balance > cfg.min_trade_usd
        and rsi_val is not None
        and dist_ema is not None
        and atr_spike is not None
        and vol_spike is not None
        and e50_val is not None
    ):
        cooldown_ok = _hours_since(last_ts, state.last_buy_ts) >= cfg.buy_cooldown_hours
        tranche_ok = state.buy_tranches_used < cfg.buy_max_tranches

        # Bottom detector boost: relax RSI threshold when bottom is detected
        effective_buy_rsi = cfg.buy_rsi_max
        if (
            cfg.bottom_boost_enabled
            and bottom_score is not None
            and bottom_score >= cfg.bottom_boost_threshold
        ):
            effective_buy_rsi = cfg.bottom_rsi_relaxed

        rsi_oversold = rsi_val <= effective_buy_rsi
        below_mean = dist_ema <= cfg.buy_dist_ema_pct
        atr_panic = cfg.buy_atr_spike_min <= atr_spike <= cfg.buy_atr_spike_max
        volume_recovery = vol_spike >= cfg.buy_volume_recovery
        rejection_ok = (not cfg.buy_require_rejection) or rejection_now
        not_parabolic = dist_ema < cfg.buy_block_above_ema_pct

        # Re-accumulation gate sekunder: EMA50(1H) > EMA200(1H) — supaya
        # trend medium tetap tidak avalanche turun.
        # Bisa di-bypass dengan cfg.buy_disable_ema_gate=True (walk-forward 4y
        # menunjukkan filter ini terlalu konservatif untuk setting current).
        ema_gate_ok = (
            cfg.buy_disable_ema_gate
            or e200_val is None
            or e50_val > e200_val
        )

        if (
            cooldown_ok
            and tranche_ok
            and rsi_oversold
            and below_mean
            and atr_panic
            and volume_recovery
            and rejection_ok
            and not_parabolic
            and ema_gate_ok
        ):
            tranche_pct = cfg.buy_tranche_pct
            if is_bullish_4h is False:  # bear regime: kecilkan size
                if cfg.bearish_block_buy:
                    return SwingDecision(
                        action=SwingAction.HOLD,
                        reason="bearish_4h: buy blocked",
                        meta=meta,
                    )
                tranche_pct *= cfg.bearish_buy_size_mult

            buy_usd = usdc_balance * tranche_pct
            if buy_usd >= cfg.min_trade_usd:
                # On-chain whale check: jika whale sangat bearish, block BUY
                if (
                    onchain_context and cfg.onchain_enabled
                    and onchain_context.is_available
                    and onchain_context.whale.fetch_ok
                    and onchain_context.whale.whale_sentiment < cfg.onchain_whale_boost_sell_threshold
                ):
                    meta_oc = dict(meta)
                    meta_oc["onchain_whale_blocked_buy"] = True
                    meta_oc["whale_sentiment"] = onchain_context.whale.whale_sentiment
                    return SwingDecision(
                        action=SwingAction.HOLD,
                        reason=(
                            f"onchain_whale_block_buy: whale_sentiment "
                            f"{onchain_context.whale.whale_sentiment:.2f} < "
                            f"{cfg.onchain_whale_boost_sell_threshold:.2f} (bearish whales)"
                        ),
                        meta=meta_oc,
                    )

                # On-chain bullish score check: block BUY jika on-chain sangat bearish
                if (
                    onchain_context and cfg.onchain_enabled
                    and onchain_context.is_available
                    and onchain_context.onchain_bullish_score < cfg.onchain_min_bullish_for_buy
                ):
                    meta_oc = dict(meta)
                    meta_oc["onchain_bullish_blocked_buy"] = True
                    meta_oc["onchain_bullish_score"] = onchain_context.onchain_bullish_score
                    return SwingDecision(
                        action=SwingAction.HOLD,
                        reason=(
                            f"onchain_bullish_block_buy: score "
                            f"{onchain_context.onchain_bullish_score:.2f} < "
                            f"{cfg.onchain_min_bullish_for_buy:.2f}"
                        ),
                        meta=meta_oc,
                    )

                meta.update({"reaccum_tranche": state.buy_tranches_used + 1})
                # Apply bottom detector boost to buy size
                if _bottom_buy_boost > 1.0:
                    buy_usd = min(buy_usd * _bottom_buy_boost, usdc_balance)
                    meta["bottom_detector_boost"] = _bottom_buy_boost
                return SwingDecision(
                    action=SwingAction.BUY,
                    reason=(
                        f"reaccum_tranche_{state.buy_tranches_used + 1}: "
                        f"RSI {rsi_val:.1f}<={cfg.buy_rsi_max:.0f} "
                        f"dist_EMA50 {dist_ema:+.1f}% "
                        f"ATR_spike {atr_spike:.2f}x "
                        f"vol_recover {vol_spike:.2f}x"
                        + (" rejection_candle" if rejection_now else "")
                        + (f" bottom_boost={_bottom_buy_boost:.2f}x" if _bottom_buy_boost > 1.0 else "")
                    ),
                    usdc_amount=buy_usd,
                    meta=meta,
                )

    # ── Shallow re-entry fallback ─────────────────────────────────────
    # Hanya aktif kalau:
    #  - sudah pernah SELL (ada cash hasil distribusi yang menunggu),
    #  - USDC ratio terhadap equity cukup besar (kalau cash sedikit,
    #    biarkan saja untuk deep-panic),
    #  - kondisi pullback ringan (RSI <= 42, harga sedikit di bawah EMA50).
    #
    # Tujuan: tidak stuck di USDC saat market trending naik tanpa pernah
    # benar-benar panic. Tranche kecil + cooldown panjang = tetap konservatif.
    # Top detector: also block shallow buy when top signal active
    if _top_swing_action in ("no_new_longs", "take_profit", "close_all"):
        pass  # Skip shallow buy — top detector active
    elif (
        cfg.enable_shallow_buy
        and (
            state.last_sell_ts is not None
            or state.last_shallow_buy_ts is None  # AUDIT-FIX 2026-06-24: cold-start bootstrap
        )
        and usdc_balance > cfg.min_trade_usd
        and rsi_val is not None
        and dist_ema is not None
        and vol_spike is not None
        and e50_val is not None
    ):
        usdc_ratio = usdc_balance / max(equity_usd, 1e-9)
        cooldown_ok = _hours_since(last_ts, state.last_shallow_buy_ts) >= cfg.shallow_cooldown_hours
        tranche_ok = state.shallow_tranches_used < cfg.shallow_max_tranches
        rsi_ok = rsi_val <= cfg.shallow_rsi_max
        below_ema_ok = dist_ema <= cfg.shallow_dist_ema_pct
        volume_ok = vol_spike >= cfg.shallow_volume_min
        not_parabolic = dist_ema < cfg.buy_block_above_ema_pct
        cash_avail = usdc_ratio >= cfg.shallow_min_usdc_pct

        # Kalau bearish 4H → tidak shallow-buy (ini designed untuk
        # uptrend pullback, bukan catching falling knife)
        bearish_block = is_bullish_4h is False

        if (
            cooldown_ok
            and tranche_ok
            and rsi_ok
            and below_ema_ok
            and volume_ok
            and not_parabolic
            and cash_avail
            and not bearish_block
        ):
            buy_usd = usdc_balance * cfg.shallow_tranche_pct
            if buy_usd >= cfg.min_trade_usd:
                meta.update({
                    "shallow_tranche": state.shallow_tranches_used + 1,
                    "is_shallow": True,
                })
                return SwingDecision(
                    action=SwingAction.BUY,
                    reason=(
                        f"shallow_reentry_{state.shallow_tranches_used + 1}: "
                        f"RSI {rsi_val:.1f}<={cfg.shallow_rsi_max:.0f} "
                        f"dist_EMA50 {dist_ema:+.1f}% "
                        f"USDC ratio {usdc_ratio*100:.0f}%"
                    ),
                    usdc_amount=buy_usd,
                    meta=meta,
                )

    return SwingDecision(action=SwingAction.HOLD, reason="no_trigger", meta=meta)


def commit(
    decision: SwingDecision,
    state: SwingPolicyState,
) -> None:
    """Update state setelah decision benar-benar dieksekusi.

    Dipisah dari ``evaluate`` agar caller bisa abort eksekusi (mis. saldo
    on-chain berubah, RPC gagal) tanpa state ter-corrupt.
    """
    if decision.action == SwingAction.SELL:
        state.last_sell_ts = decision.meta.get("ts")
        state.sell_tranches_used += 1
        if decision.meta.get("ts") is not None:
            state.register_trade(int(decision.meta["ts"]))
    elif decision.action == SwingAction.BUY:
        # Shallow buy punya counter sendiri agar deep-panic tetap tersedia
        if decision.meta.get("is_shallow"):
            state.last_shallow_buy_ts = decision.meta.get("ts")
            state.shallow_tranches_used += 1
        else:
            state.last_buy_ts = decision.meta.get("ts")
            state.buy_tranches_used += 1
        if decision.meta.get("ts") is not None:
            state.register_trade(int(decision.meta["ts"]))
