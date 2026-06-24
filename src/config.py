"""Application configuration from environment."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.constants import DEFAULT_WETH_USDC_POOL


class TradingMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Baris di .env yang nilainya kosong (RPC_HTTP_URL=) jangan timpa default Python.
        env_ignore_empty=True,
    )

    trading_mode: TradingMode = Field(default=TradingMode.PAPER)

    # Default ke RPC & pool publik Base agar bisa jalan tanpa .env (paper); untuk produksi isi .env.
    rpc_http_url: str = "https://mainnet.base.org"
    rpc_wss_url: str = "wss://mainnet.base.org"
    rpc_http_fallback_urls: str = ""  # comma-separated, untuk failover

    private_key: str = ""

    pool_address: str = DEFAULT_WETH_USDC_POOL
    pool_fee: int = 500

    ohlcv_provider: Literal["geckoterminal", "dexscreener", "binance"] = "geckoterminal"
    dexscreener_pair_url: str = ""

    account_equity_usd: float = 10_000.0
    max_risk_pct_per_trade: float = 0.01
    stop_loss_pct: float = 0.015
    take_profit_pct: float = 0.03
    trailing_activate_profit_pct: float = 0.01
    trailing_offset_pct: float = 0.005
    max_open_trades: int = 3
    cooldown_after_consecutive_losses: int = 2
    cooldown_hours: float = 4.0

    max_gas_gwei: float = 2.0
    # Minimum ETH yang harus tersisa di wallet sebagai reserve gas.
    # Bot abort swap kalau ETH balance < min_eth_for_gas + gas estimate.
    # Default 0.005 ETH (~$10 di harga $2000) cukup untuk ~50 transaksi.
    min_eth_for_gas: float = 0.005

    # Swing runner risk gates (AUDIT-FIX)
    swing_max_daily_loss_usd: float = 200.0
    swing_min_usdc_reserve_pct: float = 0.10
    min_volume_usd_1h: float = 500_000.0
    volatility_max_range_mult: float = 2.0
    pullback_touch_pct: float = 0.003
    rsi_period: int = 14
    rsi_buy_threshold: float = 45.0

    # ── RSI EMA Scalper (multi-timeframe scalping) ──────────────────────
    # Filter trend: H4 EMA200 + H1 EMA20/50, sinyal entry di 15M.
    rsi_scalp_buy_threshold: float = 35.0
    rsi_scalp_sell_threshold: float = 65.0
    rsi_sideways_low: float = 45.0
    rsi_sideways_high: float = 55.0
    ema_proximity_pct: float = 0.005
    ema_trend_200: int = 200
    ema_trend_fast: int = 20
    ema_trend_slow: int = 50
    volume_ma_period: int = 20
    min_candle_body_to_wick_ratio: float = 1.0
    ema_fast: int = 20
    ema_slow: int = 50
    fake_breakout_confirm_bars: int = 1

    # ── Toggle perbaikan strategi pullback ─────────────────────────────
    # Default = True untuk backward-compat (perilaku lama). Diuji dengan
    # mematikan keduanya di backtest untuk lihat apakah edge muncul.
    enable_trailing: bool = True
    enable_early_entry: bool = True

    # ── Strategi pengganti (Donchian breakout + ADX + ATR) ─────────────
    # Digunakan oleh strategi `breakout_atr.py` saat dipilih. Default
    # konservatif: ADX 22 = trend yang cukup jelas, channel 20 bar = ~1
    # hari trading, ATR mult dipilih agar R:R 1:2 setara dengan SL/TP
    # statis 1.5%/3.0% pada volatilitas ETH normal (~0.7%/jam).
    breakout_channel_period: int = 20
    breakout_adx_min: float = 22.0
    breakout_atr_period: int = 14
    breakout_atr_sl_mult: float = 2.0
    breakout_atr_tp_mult: float = 4.0
    # Strategi yang dipakai: "pullback" (default, eksisting) atau "breakout".
    strategy: str = "pullback"

    # ── Regime detector & gating ──────────────────────────────────────
    # Wrapper "regime-gated" hanya membuka entry saat regime cocok dengan
    # ``regime_allow_entry`` (kombinasi yang diizinkan, mis. {trend_up}).
    # Karakteristik long-only seperti pullback & breakout butuh trend up.
    regime_adx_min: float = 22.0          # ADX minimal agar dianggap trending
    regime_adx_low_max: float = 18.0      # ADX di bawah ini = range
    regime_lookback_bars: int = 12        # bar untuk hitung slope EMA50
    regime_min_consecutive: int = 3       # bar berturut-turut agar regime "smoothed"
    regime_allow_entry: str = "trend_up"  # comma-separated: trend_up,trend_down,range,uncertain
    regime_inner_strategy: str = "breakout"  # strategi yang dibungkus oleh gate

    # ── Bollinger mean-reversion ──────────────────────────────────────
    # Hipotesis: di pasar range, harga sering balik dari band bawah.
    # Entry: close <= lower band, RSI < threshold.
    # Exit: TP di middle band (rata-rata), SL di ATR × mult di bawah entry.
    bb_period: int = 20
    bb_k: float = 2.0
    bb_rsi_max: float = 35.0
    bb_atr_sl_mult: float = 1.5
    bb_min_band_width_pct: float = 1.5  # minimal lebar band % agar tidak entry di volatilitas mati

    # ── Swing accumulator: parameter trend filter & sinyal ────────────
    # Strategi ini punya tujuan beda: NAMBAH JUMLAH ETH lewat round-trip
    # jual-saat-euphoric → beli-saat-panic. Filter trend pakai EMA100/200
    # di 4H (lebih lambat dari pullback strategy yang pakai EMA20/50).
    swing_ema_trend_fast: int = 100   # EMA cepat untuk trend filter (4H)
    swing_ema_trend_slow: int = 200   # EMA lambat untuk trend filter (4H)
    swing_ema_dev_ref: int = 50       # MA referensi untuk hitung "harga jauh dari MA"

    # Distribution (sell ETH→USDC) — euphoric / overextended
    swing_sell_rsi_min: float = 75.0          # RSI 1H minimal agar boleh sell
    swing_sell_dist_ema_pct: float = 6.0      # harga >= +6% dari EMA50 1H
    swing_sell_volume_spike: float = 1.5      # volume bar >= 1.5× MA20
    swing_sell_bb_period: int = 20
    swing_sell_bb_k: float = 2.0
    # Partial distribution: jual bertahap dalam beberapa "tranche".
    # 0.30 = jual 30% dari saldo ETH per sinyal; bisa diulang setelah cooldown.
    swing_sell_tranche_pct: float = 0.30
    swing_sell_max_tranches: int = 3          # maksimal tranche per cycle euphoria
    swing_sell_cooldown_hours: float = 12.0
    # Anti panic-sell: jangan jual saat harga sudah jatuh keras
    swing_sell_block_atr_spike: float = 2.5   # ATR spike > 2.5× = panic, blokir sell

    # Re-accumulation (buy USDC→ETH) — panic / pullback
    swing_buy_rsi_max: float = 35.0           # RSI 1H <= 35 (relaxed)
    swing_buy_dist_ema_pct: float = -3.0      # harga <= -3% dari EMA50 1H
    swing_buy_atr_spike_min: float = 1.0      # ATR spike >= 1.0× (panic confirmation)
    swing_buy_atr_spike_max: float = 4.5      # tapi <= 4.5× (jangan beli flash-crash kering)
    swing_buy_volume_recovery: float = 0.9    # volume recovery >= 0.9× MA20
    swing_buy_require_rejection: bool = False # bullish rejection candle opsional
    swing_buy_tranche_pct: float = 0.35       # pakai 35% dari saldo USDC per buy
    swing_buy_max_tranches: int = 3
    swing_buy_cooldown_hours: float = 12.0

    # Anti-FOMO: jangan beli kalau harga terlalu jauh DI ATAS EMA50 (parabolic)
    swing_buy_block_above_ema_pct: float = 8.0

    # ── Shallow re-entry tier ─────────────────────────────────────────
    # Tier-2 BUY yang LEBIH LONGGAR — hanya aktif setelah pernah SELL
    # (state.last_sell_ts is not None). Tujuannya: tidak stuck di USDC
    # saat market trending naik tanpa RSI<30 / ATR spike ekstrem.
    # Tranche lebih kecil (default 0.20 vs 0.35 untuk deep-panic),
    # cooldown lebih panjang agar tidak overtrading.
    swing_enable_shallow_buy: bool = True
    swing_shallow_rsi_max: float = 42.0           # RSI 1H <= 42 (vs 30 di tier deep)
    swing_shallow_dist_ema_pct: float = -1.0      # harga <= -1% dari EMA50 (vs -3%)
    swing_shallow_volume_min: float = 0.8         # volume >= 0.8× MA20 (vs 1.2)
    swing_shallow_tranche_pct: float = 0.20       # 20% USDC per re-entry
    swing_shallow_max_tranches: int = 4           # boleh re-entry beberapa kali
    swing_shallow_cooldown_hours: float = 18.0    # cooldown lebih panjang
    swing_shallow_min_usdc_pct: float = 0.15      # hanya aktif kalau USDC >= 15% equity

    # Risk control
    swing_max_trades_per_day: int = 8         # batasi overtrading (relaxed)
    swing_emergency_dd_pct: float = 15.0      # halt trading kalau equity USD turun >= 15% dari peak
    swing_min_trade_usd: float = 50.0         # jangan eksekusi tranche di bawah ini
    swing_min_trade_eth: float = 0.005        # idem untuk sisi sell

    # Bearish-mode throttle
    swing_bearish_buy_size_mult: float = 0.4  # kalau EMA100<=EMA200 (bearish), kecilkan tranche buy
    swing_bearish_block_buy: bool = False     # ATAU blokir total kalau diset True

    # Bull-mode SELL block (anti-FOMO-out di trend bull asli)
    # Saat strong bull terdeteksi (close 4H > EMA200×(1+min_dist) DAN EMA100>EMA200),
    # blokir aksi SELL agar tidak menjual ETH di tengah rally besar.
    # Berdasarkan walk-forward 8-fold 4y: meningkatkan mean growth dari +15% ke +50%
    # dan jumlah fold positif dari 3/8 ke 5/8.
    # Default OFF agar perilaku bot existing tidak berubah; aktifkan via .env.
    swing_bull_block_sell: bool = False
    swing_bull_min_dist_ema200_pct: float = 5.0  # close 4H > EMA200 4H × (1 + this/100)

    # MTF (Multi-Timeframe) Block SELL saat 1D parabolic.
    # 1D candle di-resample dari 4H input di policy.evaluate (no extra fetch).
    # Walk-forward 8-fold 4y, threshold 10%:
    #   bull_block + MTF mean +96.7% (vs +95.9% bull only)
    #   min fold       : +33.5% (vs +27.9% bull only) — +5.6pp downside protection.
    # Default OFF agar perilaku bot existing tidak berubah; aktifkan via .env.
    swing_mtf_block_sell_1d_parabolic: bool = False
    swing_mtf_block_sell_1d_parabolic_pct: float = 10.0

    # BTC cross-pair: BLOCK SELL ETH saat BTC RSI overbought.
    # Fetch BTC/USDT (timeframe via swing_btc_timeframe) di runner per tick,
    # hitung RSI(14). Saat RSI >= threshold, block aksi SELL.
    # Walk-forward 8-fold 4y, sweet spot:
    #   BTC 4H RSI14 t=70: mean +118.7% (vs +95.9% bull only) — +22.8pp
    #   Min fold +58.7% (vs +27.9% bull only) — +30.8pp downside protection
    #   Stdev terendah dari semua varian
    # Default OFF; aktifkan via .env.
    swing_btc_block_sell_overbought: bool = False
    swing_btc_overbought_rsi: float = 70.0   # 70 optimal (75 production lama)
    swing_btc_timeframe: str = "4h"          # "1h" atau "4h" (4H lebih konsisten)

    # Buy: disable ema_gate filter (EMA50 1H > EMA200 1H gate sebelum BUY).
    # Walk-forward 8-fold 4y dengan setting current production:
    #   ema_gate ON  : mean +145.6%, min +89.8%
    #   ema_gate OFF : mean +155.1%, min +98.4%  (winner +9.5pp)
    # Filter ternyata terlalu konservatif — miss good bottom buy lebih sering
    # daripada save dari catastrophic loss. Default OFF jadi makna False=ON
    # untuk backward-compat (lebih intuitif: false=feature OFF, gate masih aktif).
    swing_buy_disable_ema_gate: bool = True   # bypass EMA50>EMA200 gate

    # ── On-chain data integration ────────────────────────────────────
    # Whale detector, on-chain price, liquidity monitor.
    # Semua on-chain data di-fetch via OnchainAggregator di runner.
    onchain_enabled: bool = True
    onchain_whale_threshold_eth: float = 5.0      # min ETH transfer = whale
    onchain_whale_threshold_usdc: float = 10_000.0  # min USDC transfer = whale
    onchain_whale_lookback_blocks: int = 300      # ~10 menit di Base (2s/block)
    onchain_liq_lookback_blocks: int = 600        # ~20 menit
    onchain_thin_liq_threshold: float = 1e15      # minimum L dianggap safe
    onchain_price_cache_ttl: float = 10.0         # cache harga on-chain (detik)
    onchain_whale_cache_ttl: float = 30.0         # cache whale data (detik)
    onchain_liq_cache_ttl: float = 30.0           # cache liquidity data (detik)

    # ── Scalping accumulator: TF kecil (1m/5m/15m) ──────────────────────
    # Strategi terpisah dari swing. Tujuan sama (nambah ETH) tapi pakai
    # indikator & threshold yang cocok untuk noise TF rendah.
    # Logic: VWAP cross + RSI short + momentum + volume spike micro.
    scalp_timeframe: str = "5m"               # "1m", "5m", atau "15m"
    scalp_rsi_period: int = 7                  # RSI pendek (vs 14 di swing)
    scalp_ema_fast: int = 9                    # EMA cepat
    scalp_ema_slow: int = 21                   # EMA lambat
    scalp_vwap_period: int = 20                # rolling VWAP window (bars)
    scalp_momentum_period: int = 5             # momentum lookback

    # SELL (distribute ETH saat micro-euphoria)
    scalp_sell_rsi_min: float = 65.0           # RSI >= 65 (optimal dari sweep)
    scalp_sell_momentum_min: float = 0.3       # momentum% >= 0.3 (tuned: 0.3 = 0.5 identik)
    scalp_sell_volume_spike: float = 1.3       # volume >= 1.3x MA (tuned down dari 1.8)
    scalp_sell_above_vwap: bool = True         # close > VWAP
    scalp_sell_tranche_pct: float = 0.15       # 15% ETH per trade (kecil)
    scalp_sell_max_tranches: int = 5
    scalp_sell_cooldown_min: float = 60.0      # cooldown 60 menit (optimal: lebih selektif)

    # BUY (re-accumulate saat micro-panic)
    scalp_buy_rsi_max: float = 30.0            # RSI <= 30 (optimal dari sweep, bukan 35/40)
    scalp_buy_momentum_max: float = -0.3       # momentum negatif (mirror sell)
    scalp_buy_volume_spike: float = 1.5        # volume spike konfirmasi
    scalp_buy_below_vwap: bool = True          # close < VWAP
    scalp_buy_tranche_pct: float = 0.20        # 20% USDC per trade
    scalp_buy_max_tranches: int = 5
    scalp_buy_cooldown_min: float = 60.0       # cooldown 60 menit

    # Risk
    scalp_max_trades_per_day: int = 20         # scalping = banyak trade
    scalp_emergency_dd_pct: float = 15.0       # halt lebih ketat (15% vs 25%)
    scalp_min_trade_usd: float = 30.0
    scalp_min_trade_eth: float = 0.003
    scalp_min_edge_vs_cost_mult: float = 2.0   # skip kalau expected edge < 2x cost

    # Trend filter (pakai EMA fast/slow di TF utama)
    # Default FALSE untuk scalp: overbought/oversold sudah cukup sebagai filter.
    # Kalau True: sell hanya saat EMA9<EMA21 (downtrend), buy hanya saat EMA9>EMA21.
    scalp_require_trend_align: bool = False

    slippage_bps: int = 50
    tx_deadline_seconds: int = 120
    max_tx_retries: int = 3
    tx_retry_base_delay_sec: float = 2.0

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    log_dir: Path = Path("./logs")
    trade_history_file: Path = Path("./logs/trades_history.csv")
    event_log_file: Path = Path("./logs/events.csv")

    dashboard_refresh_sec: float = 2.0

    # ── Scanner: cadence, universe & data sources ─────────────────────
    # All keys below back the Base Token Momentum Scanner. They ride on
    # the same `pydantic-settings` machinery so they read transparently
    # from `.env` (case-insensitive). Defaults match the Configuration
    # Keys table in `.kiro/specs/base-token-momentum-scanner/design.md`.
    scan_interval_sec: int = 300
    max_universe_size: int = 80
    min_liquidity_usd: float = 50_000.0
    min_pool_age_sec: int = 86_400
    primary_source_timeout_sec: float = 5.0

    # ── Scanner: safety screen ────────────────────────────────────────
    safety_profile: Literal["strict", "moderate", "minimal"] = "strict"
    max_top_holder_pct: float = 0.20
    # Comma-separated list of known LP-locker contract addresses. Parsed
    # downstream (in config_view) into a sorted tuple of lowercase 0x… strings.
    known_locker_addresses: str = ""
    honeypot_probe_usd: float = 50.0
    honeypot_max_slippage_pct: float = 25.0

    # ── Scanner: signal — volume spike (Req 3) ────────────────────────
    volume_recent_window_min: int = 60
    volume_spike_floor_ratio: float = 1.5
    volume_spike_saturation_ratio: float = 8.0

    # ── Scanner: signal — price breakout (Req 4) ──────────────────────
    breakout_lookback_bars: int = 24
    breakout_min_margin_pct: float = 1.0
    breakout_saturation_pct: float = 15.0

    # ── Scanner: signal — liquidity growth (Req 5) ────────────────────
    liquidity_growth_window_min: int = 60
    liquidity_growth_floor_pct: float = 2.0
    liquidity_growth_saturation_pct: float = 25.0

    # ── Scanner: signal — unique buyer growth (Req 6) ─────────────────
    buyer_growth_window_min: int = 60
    buyer_growth_floor_count: int = 5
    buyer_growth_saturation_delta: int = 30

    # ── Scanner: signal — buy/sell imbalance (Req 7) ──────────────────
    imbalance_window_min: int = 60
    imbalance_floor_ratio: float = 0.10
    imbalance_saturation_ratio: float = 0.50

    # ── Scanner: composite ranker weights (Req 8) ─────────────────────
    weight_volume_spike: float = 0.25
    weight_price_breakout: float = 0.25
    weight_liquidity_growth: float = 0.15
    weight_unique_buyer_growth: float = 0.20
    weight_buy_sell_imbalance: float = 0.15

    # ── Scanner: watchlist output (Req 9) ─────────────────────────────
    watchlist_top_n: int = 20
    watchlist_include_rejected: bool = False
    watchlist_csv_file: Path = Path("./logs/watchlist.csv")

    # ── Scanner: alerts (Req 10) ──────────────────────────────────────
    alert_score_threshold: float = 0.60
    alert_cooldown_sec: int = 7200

    # ── Scanner: dashboard (Req 11) ───────────────────────────────────
    # `dashboard_refresh_sec` is shared with the existing accumulator
    # dashboard and is declared above; the scanner reads the same value.
    dashboard_top_n: int = 10

    # ── Scanner: RPC budget & observability (Reqs 13, 15) ─────────────
    rpc_budget_per_tick: int = 600
    scanner_events_file: Path = Path("./logs/scanner_events.csv")
    scanner_cooldown_file: Path = Path("./logs/scanner_cooldown.json")

    # ── Scanner: per-field validators (Req 14.3, 7.7) ─────────────────
    @field_validator("alert_score_threshold")
    @classmethod
    def _validate_alert_score_threshold(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError(
                "ALERT_SCORE_THRESHOLD must be within the inclusive range [0.0, 1.0]"
            )
        return v

    @field_validator(
        "weight_volume_spike",
        "weight_price_breakout",
        "weight_liquidity_growth",
        "weight_unique_buyer_growth",
        "weight_buy_sell_imbalance",
    )
    @classmethod
    def _validate_weight_non_negative(cls, v: float, info) -> float:
        if v < 0.0:
            raise ValueError(
                f"WEIGHT_{info.field_name.removeprefix('weight_').upper()} "
                "must be greater than or equal to 0"
            )
        return v

    @field_validator("min_liquidity_usd")
    @classmethod
    def _validate_min_liquidity_usd(cls, v: float) -> float:
        if v <= 0.0:
            raise ValueError("MIN_LIQUIDITY_USD must be strictly greater than 0")
        return v

    @field_validator("imbalance_window_min")
    @classmethod
    def _validate_imbalance_window_min(cls, v: int) -> int:
        if not (5 <= v <= 240):
            raise ValueError(
                "IMBALANCE_WINDOW_MIN must be within the inclusive range [5, 240] minutes"
            )
        return v

    @field_validator("imbalance_floor_ratio")
    @classmethod
    def _validate_imbalance_floor_ratio(cls, v: float) -> float:
        if not (0.0 <= v <= 0.99):
            raise ValueError(
                "IMBALANCE_FLOOR_RATIO must be within the inclusive range [0.0, 0.99]"
            )
        return v

    # ── Scanner: cross-field model validators (Reqs 7.7, 14.3, 14.5, 14.6) ──
    @model_validator(mode="after")
    def _validate_imbalance_saturation_bounds(self) -> "Settings":
        if self.imbalance_saturation_ratio <= self.imbalance_floor_ratio:
            raise ValueError(
                "IMBALANCE_SATURATION_RATIO must be strictly greater than "
                "IMBALANCE_FLOOR_RATIO"
            )
        if self.imbalance_saturation_ratio > 1.0:
            raise ValueError("IMBALANCE_SATURATION_RATIO must be less than or equal to 1.0")
        return self

    @model_validator(mode="after")
    def _validate_at_least_one_positive_weight(self) -> "Settings":
        weights = (
            self.weight_volume_spike,
            self.weight_price_breakout,
            self.weight_liquidity_growth,
            self.weight_unique_buyer_growth,
            self.weight_buy_sell_imbalance,
        )
        if not any(w > 0.0 for w in weights):
            raise ValueError(
                "At least one WEIGHT_<SIGNAL> setting must be strictly greater than 0"
            )
        return self

    @model_validator(mode="after")
    def _validate_safety_profile_and_rpc_url(self) -> "Settings":
        # Defense-in-depth: the Literal type already restricts safety_profile,
        # but we re-check explicitly so the error message identifies the key
        # by its env-var name (Req 14.4) and matches Req 14.6 wording.
        if self.safety_profile not in ("strict", "moderate", "minimal"):
            raise ValueError(
                "SAFETY_PROFILE must be one of: strict, moderate, minimal"
            )
        if not self.rpc_http_url or not self.rpc_http_url.strip():
            raise ValueError("RPC_HTTP_URL must be set and non-empty")
        return self


def load_settings() -> Settings:
    return Settings()
