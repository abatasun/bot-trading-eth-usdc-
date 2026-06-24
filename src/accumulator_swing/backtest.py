"""Backtest swing-accumulator: ukur pertumbuhan jumlah ETH.

Metrik utama yang dilaporkan:

- ``initial_eth`` / ``final_eth``                : saldo ETH awal & akhir.
- ``eth_growth_pct``                              : (final - initial) / initial × 100.
- ``trades`` / ``wins`` / ``losses`` / ``win_rate``.
- ``profit_factor``                               : sum win-USD / |sum lose-USD| per round-trip.
- ``max_drawdown_pct``                            : drawdown dari peak equity USD (mark-to-market).
- ``sharpe_proxy``                                : Sharpe-like dari distribusi PnL per round-trip.
- ``avg_buy_price`` / ``avg_sell_price``          : weighted average per leg.
- Perbandingan vs ``buy_and_hold_eth``            : jumlah ETH bila modal awal langsung
                                                    dipakai beli ETH di bar pertama dan di-HODL.

Round-trip
----------
Backtest melacak average cost basis ETH yang dipegang. Saat strategi
SELL, USDC yang masuk dibandingkan dengan basis-ETH × harga jual untuk
hitung PnL USD round-trip. Saat strategi BUY kembali, jumlah ETH yang
dibeli dengan USDC tersebut DIBANDINGKAN dengan ETH yang dijual
sebelumnya — selisihnya adalah ETH gain (atau loss) per round-trip.

Catatan: bila harga ETH jatuh tajam dan tidak pernah recover, nilai USD
final bisa lebih rendah dari awal. Itu BUKAN kegagalan strategi —
strategi ini accumulate ETH, bukan menjaga nilai dolar. Verdict harus
selalu dibaca berdampingan: ``eth_growth_pct`` (paling penting) +
``max_drawdown_pct`` (untuk evaluasi risk).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from statistics import mean, pstdev
from typing import List, Optional, Tuple

from src.accumulator_swing.policy import (
    SwingAction,
    SwingDecision,
    SwingPolicyConfig,
    SwingPolicyState,
    commit,
    evaluate,
)
from src.backtest.costs import CostModel
from src.bottom_detector.bridge import compute_bottom_score
from src.config import Settings
from src.models import Candle

logger = logging.getLogger(__name__)


def _compute_bottom_score_safe(candles_4h: List[Candle]) -> Optional[float]:
    """Compute bottom score, return None on failure.

    Only compute if we have enough data and cache result per 4H bar
    to avoid recomputing on every 1H tick.
    """
    if len(candles_4h) < 50:
        return None
    # Use last 4H bar timestamp as cache key
    cache_key = candles_4h[-1].ts if candles_4h else 0
    if hasattr(_compute_bottom_score_safe, "_cache"):
        cached_ts, cached_score = _compute_bottom_score_safe._cache
        if cached_ts == cache_key:
            return cached_score
    try:
        score = compute_bottom_score(candles_4h)
        _compute_bottom_score_safe._cache = (cache_key, score)  # type: ignore
        return score
    except Exception:
        return None


@dataclass
class SwingTrade:
    """Satu eksekusi swap (BUY atau SELL leg)."""

    ts: int
    action: str        # "buy" | "sell"
    price: float
    eth_delta: float   # +ve untuk buy, -ve untuk sell
    usdc_delta: float  # +ve untuk sell, -ve untuk buy
    fee_usd: float
    reason: str


@dataclass
class RoundTrip:
    """Pasangan SELL → BUY berikutnya yang membentuk satu round-trip.

    PnL USD = (USDC dari sell) - (USDC dipakai untuk buy back size yang sama)
    ETH gain = (ETH yg dibeli kembali) - (ETH yg dijual) — ini metrik utama.
    """

    sell_ts: int
    buy_ts: int
    sell_price: float
    buy_price: float
    eth_sold: float
    eth_bought: float
    eth_gain: float        # ETH yang bertambah dari round-trip ini
    pnl_usd: float
    fees_usd: float


@dataclass
class SwingBacktestResult:
    # Saldo
    initial_eth: float = 0.0
    initial_usdc: float = 0.0
    final_eth: float = 0.0
    final_usdc: float = 0.0
    final_value_usd: float = 0.0

    # Akumulasi ETH (metrik utama)
    eth_growth_pct: float = 0.0
    eth_accumulated: float = 0.0          # final_eth - initial_eth
    buy_and_hold_eth: float = 0.0         # baseline: full lump-sum di start
    eth_growth_vs_hodl_pct: float = 0.0   # selisih relatif vs hodl

    # Round-trip stats
    trades: int = 0       # jumlah eksekusi (buy+sell legs total)
    round_trips: int = 0
    wins: int = 0         # round-trip yang menambah ETH (eth_gain > 0)
    losses: int = 0       # round-trip yang mengurangi ETH (eth_gain <= 0)
    win_rate: float = 0.0
    profit_factor: float = 0.0      # USD-based (legacy, sering misleading)
    eth_profit_factor: float = 0.0  # ETH-based: sum(eth_gain win) / |sum(eth_gain lose)|
    expectancy_usd: float = 0.0
    expectancy_eth: float = 0.0     # rata-rata ETH gain per round-trip
    avg_buy_price: float = 0.0
    avg_sell_price: float = 0.0

    # Risk
    max_drawdown_pct: float = 0.0
    sharpe_proxy: float = 0.0

    # Cost
    total_fees_usd: float = 0.0
    bars_analyzed: int = 0

    # Detail
    trade_journal: List[SwingTrade] = field(default_factory=list)
    round_trip_journal: List[RoundTrip] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)
    blocked_reasons_count: dict = field(default_factory=dict)

    def summary(self) -> str:
        bar = "=" * 64
        verdict = self._verdict()
        return "\n".join([
            bar,
            "  SWING ACCUMULATOR — RINGKASAN",
            bar,
            f"  Bars dianalisis    : {self.bars_analyzed}",
            f"  Saldo awal         : {self.initial_eth:.6f} ETH + ${self.initial_usdc:,.2f}",
            f"  Saldo akhir        : {self.final_eth:.6f} ETH + ${self.final_usdc:,.2f}",
            f"  Nilai dolar akhir  : ${self.final_value_usd:,.2f}",
            "",
            "  AKUMULASI ETH (METRIK UTAMA)",
            f"  ETH bertambah      : {self.eth_accumulated:+.6f} ETH",
            f"  ETH growth         : {self.eth_growth_pct:+.2f}%",
            f"  vs Buy & HODL ETH  : {self.buy_and_hold_eth:.6f} ETH "
            f"({self.eth_growth_vs_hodl_pct:+.2f}% selisih)",
            "",
            "  STATISTIK TRADE",
            f"  Eksekusi total     : {self.trades}",
            f"  Round-trips        : {self.round_trips}  ({self.wins}W / {self.losses}L)  "
            f"(berdasar ETH gain)",
            f"  Win rate (ETH)     : {self.win_rate*100:.1f}%",
            f"  Profit factor (ETH): {self._fmt_eth_pf()}   <- METRIK UTAMA untuk akumulasi",
            f"  Profit factor (USD): {self._fmt_pf()}   (informational, sering misleading)",
            f"  Expectancy ETH/round: {self.expectancy_eth:+.6f} ETH",
            f"  Expectancy USD/round: ${self.expectancy_usd:+,.2f}",
            f"  Avg buy / sell px  : ${self.avg_buy_price:,.2f} / ${self.avg_sell_price:,.2f}",
            f"  Max drawdown $     : {self.max_drawdown_pct:.2f}%",
            f"  Sharpe proxy       : {self.sharpe_proxy:.2f}",
            f"  Total fees         : ${self.total_fees_usd:,.2f}",
            "",
            f"  Verdict            : {verdict}",
            bar,
        ])

    def _fmt_pf(self) -> str:
        return "inf" if self.profit_factor == float("inf") else f"{self.profit_factor:.2f}"

    def _fmt_eth_pf(self) -> str:
        return "inf" if self.eth_profit_factor == float("inf") else f"{self.eth_profit_factor:.2f}"

    def _verdict(self) -> str:
        if self.bars_analyzed < 200:
            return "DATA TIDAK CUKUP — perlu lebih banyak bar"
        if self.round_trips < 5:
            # Tampilkan ETH growth tapi note bahwa sample kecil
            if self.eth_growth_pct > 0:
                return f"PROMISING ({self.eth_growth_pct:+.1f}% ETH) — sample {self.round_trips} round-trips terlalu kecil; perlu data lebih panjang"
            return "ROUND-TRIPS TERLALU SEDIKIT untuk disimpulkan"
        if self.eth_growth_pct <= 0:
            return "TIDAK ADA AKUMULASI — strategi tidak menambah ETH"
        if self.eth_growth_vs_hodl_pct <= 0:
            return f"KALAH HODL ({self.eth_growth_vs_hodl_pct:+.1f}%) — di window ini HODL menang"
        if self.eth_growth_pct < 1.0:
            return "MARJINAL — pertumbuhan ETH < 1%, edge tipis"
        if self.eth_growth_pct < 5.0:
            return "OKE — ada akumulasi konsisten, validasi walk-forward"
        return "BAGUS — pertumbuhan ETH signifikan; tetap cek out-of-sample"


def _max_drawdown_pct(equity: List[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    max_dd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            dd = (peak - v) / peak
            if dd > max_dd:
                max_dd = dd
    return float(max_dd * 100)


def _sharpe_proxy(pnls: List[float]) -> float:
    if len(pnls) < 2:
        return 0.0
    mu = mean(pnls)
    sd = pstdev(pnls)
    if sd == 0 or math.isclose(sd, 0.0):
        return 0.0
    return float(mu / sd)


def _slice_4h_upto(candles_4h: List[Candle], ts_1h: int) -> List[Candle]:
    """Ambil candle 4H yang ts <= ts_1h (semua bar 4H sebelum/== bar 1H ini)."""
    out = [c for c in candles_4h if c.ts <= ts_1h]
    return out


def _slice_btc_upto(
    btc_candles_1h: Optional[List[Candle]], ts_eth: int
) -> Optional[List[Candle]]:
    """Slice BTC 1H candles up to ts_eth.

    Return None bila btc_candles_1h None untuk signal "no BTC data".
    Asumsi caller pass BTC sudah sorted ascending — slice via binary search.
    """
    if btc_candles_1h is None:
        return None
    # Binary search untuk efisiensi (di-call ribuan kali di walk-forward)
    lo, hi = 0, len(btc_candles_1h)
    while lo < hi:
        mid = (lo + hi) // 2
        if btc_candles_1h[mid].ts <= ts_eth:
            lo = mid + 1
        else:
            hi = mid
    return btc_candles_1h[:lo]


def _match_round_trips(
    journal: List[SwingTrade],
) -> Tuple[List[RoundTrip], float, float]:
    """Pasangkan SELL dengan BUY berikutnya untuk hitung PnL round-trip.

    Algoritma sederhana: setiap SELL membuat "open leg" yang menunggu BUY
    berikutnya. Saat BUY datang, ambil ETH yang dibeli dan compare
    dengan ETH yang dijual di leg terbuka teratas (FIFO). Selisih jumlah
    ETH = ``eth_gain`` round-trip.

    Bila SELL > BUY (sisa ETH belum dibeli kembali) — diabaikan untuk
    statistik round-trip (tidak counted sebagai win/loss).
    """
    open_sells: List[Tuple[SwingTrade]] = []  # leg (sell) yang menunggu buyback
    rts: List[RoundTrip] = []

    # Track average prices
    total_buy_usd = 0.0
    total_buy_eth = 0.0
    total_sell_usd = 0.0
    total_sell_eth = 0.0

    for t in journal:
        if t.action == "buy":
            total_buy_usd += -t.usdc_delta
            total_buy_eth += t.eth_delta
        else:
            total_sell_usd += t.usdc_delta
            total_sell_eth += -t.eth_delta

    # Round-trip matching: FIFO sell → buy
    pending_sell: List[SwingTrade] = []
    for t in journal:
        if t.action == "sell":
            pending_sell.append(t)
        elif t.action == "buy" and pending_sell:
            sell = pending_sell.pop(0)
            eth_sold = -sell.eth_delta
            eth_bought = t.eth_delta
            usd_from_sell = sell.usdc_delta
            usd_for_buy = -t.usdc_delta
            # PnL USD = USDC didapat saat sell - USDC dipakai untuk buy back
            # (asumsi quantity matched untuk evaluasi cycle ini; size
            # boleh tidak persis sama karena strategy tranche pct)
            pnl = usd_from_sell - usd_for_buy
            eth_gain = eth_bought - eth_sold
            fees = sell.fee_usd + t.fee_usd
            rts.append(RoundTrip(
                sell_ts=sell.ts,
                buy_ts=t.ts,
                sell_price=sell.price,
                buy_price=t.price,
                eth_sold=eth_sold,
                eth_bought=eth_bought,
                eth_gain=eth_gain,
                pnl_usd=pnl,
                fees_usd=fees,
            ))

    avg_buy_px = (total_buy_usd / total_buy_eth) if total_buy_eth > 0 else 0.0
    avg_sell_px = (total_sell_usd / total_sell_eth) if total_sell_eth > 0 else 0.0
    return rts, avg_buy_px, avg_sell_px


def run_backtest(
    settings: Settings,
    candles_1h: List[Candle],
    candles_4h: List[Candle],
    *,
    initial_eth: float = 0.0,
    initial_usdc: float = 1_000.0,
    cfg: Optional[SwingPolicyConfig] = None,
    cost_model: Optional[CostModel] = None,
    warmup_bars: int = 220,  # cukup untuk EMA200 + buffer
    btc_candles_1h: Optional[List[Candle]] = None,
) -> SwingBacktestResult:
    """Jalankan backtest swing-accumulator pada data 1H + 4H.

    ``initial_eth`` & ``initial_usdc`` boleh bebas. Skenario realistis:
    mulai dari ETH yang sudah dipegang (mis. 1 ETH) tanpa USDC — strategi
    akan mulai dengan jual saat euphoric → kumpulkan USDC → beli kembali.
    Atau mulai dari pure USDC: strategi akan tunggu panic untuk akumulasi.

    ``btc_candles_1h`` (opsional): BTC 1H candles untuk cross-pair signals.
    Hanya dipakai bila cfg.btc_block_sell_overbought=True. Backtest akan
    slice BTC up to current ETH bar.ts agar tidak ada lookahead bias.
    """
    cfg = cfg or SwingPolicyConfig.from_settings(settings)
    costs = cost_model or CostModel.from_settings(settings)

    state = SwingPolicyState()
    eth = float(initial_eth)
    usdc = float(initial_usdc)
    journal: List[SwingTrade] = []
    equity_curve: List[float] = []
    blocked: dict = {}

    if len(candles_1h) <= warmup_bars + 1:
        logger.warning(
            "Data 1H terlalu pendek (%d bar, perlu > %d).",
            len(candles_1h), warmup_bars + 1,
        )

    bars_analyzed = 0
    total_fees = 0.0

    # Init equity peak agar emergency-stop bisa hitung DD dari awal
    state.equity_peak_usd = eth * float(candles_1h[warmup_bars].close) + usdc if (
        len(candles_1h) > warmup_bars
    ) else (eth * float(candles_1h[-1].close) + usdc)

    for i in range(warmup_bars, len(candles_1h)):
        slice_1h = candles_1h[: i + 1]
        bar = slice_1h[-1]
        slice_4h = _slice_4h_upto(candles_4h, bar.ts)

        price = float(bar.close)
        equity = eth * price + usdc
        bars_analyzed += 1

        decision = evaluate(
            slice_1h,
            slice_4h,
            state,
            cfg,
            eth_balance=eth,
            usdc_balance=usdc,
            equity_usd=equity,
            btc_candles_1h=_slice_btc_upto(btc_candles_1h, bar.ts),
            bottom_score=_compute_bottom_score_safe(slice_4h),
        )

        if decision.action == SwingAction.HOLD:
            blocked[decision.reason] = blocked.get(decision.reason, 0) + 1
        elif decision.action == SwingAction.SELL:
            eth_to_sell = decision.eth_amount
            if eth_to_sell > 0 and eth >= eth_to_sell:
                proceeds = costs.sell_usdc_out(eth_to_sell, price)
                gas = costs.gas_usd_per_swap
                fee_usd = max(0.0, eth_to_sell * price - proceeds) + gas
                if proceeds > gas:
                    eth -= eth_to_sell
                    usdc += proceeds - gas
                    total_fees += fee_usd
                    journal.append(SwingTrade(
                        ts=int(decision.meta.get("ts", bar.ts)),
                        action="sell",
                        price=price,
                        eth_delta=-eth_to_sell,
                        usdc_delta=proceeds - gas,
                        fee_usd=fee_usd,
                        reason=decision.reason,
                    ))
                    commit(decision, state)
        elif decision.action == SwingAction.BUY:
            usd_to_spend = decision.usdc_amount
            gas = costs.gas_usd_per_swap
            if usd_to_spend > 0 and usdc >= usd_to_spend + gas:
                eth_out = costs.buy_eth_out(usd_to_spend, price)
                if eth_out > 0:
                    fee_usd = max(0.0, usd_to_spend - eth_out * price) + gas
                    eth += eth_out
                    usdc -= (usd_to_spend + gas)
                    total_fees += fee_usd
                    journal.append(SwingTrade(
                        ts=int(decision.meta.get("ts", bar.ts)),
                        action="buy",
                        price=price,
                        eth_delta=eth_out,
                        usdc_delta=-usd_to_spend,
                        fee_usd=fee_usd,
                        reason=decision.reason,
                    ))
                    commit(decision, state)

        equity_curve.append(eth * price + usdc)

    # Statistik akhir
    final_price = float(candles_1h[-1].close) if candles_1h else 0.0
    final_value = eth * final_price + usdc

    rts, avg_buy_px, avg_sell_px = _match_round_trips(journal)
    pnls = [r.pnl_usd for r in rts]
    eth_gains = [r.eth_gain for r in rts]
    # Win/Loss berdasar ETH gain (sesuai tujuan strategi: tambah ETH)
    wins = sum(1 for g in eth_gains if g > 0)
    losses = sum(1 for g in eth_gains if g <= 0)
    win_rate = wins / len(rts) if rts else 0.0

    # USD profit factor (legacy)
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = sum(p for p in pnls if p < 0)
    pf = (gross_profit / abs(gross_loss)) if gross_loss < 0 else (
        float("inf") if gross_profit > 0 else 0.0
    )
    # ETH profit factor (utama untuk strategi accumulation)
    eth_gross_gain = sum(g for g in eth_gains if g > 0)
    eth_gross_loss = sum(g for g in eth_gains if g < 0)
    eth_pf = (eth_gross_gain / abs(eth_gross_loss)) if eth_gross_loss < 0 else (
        float("inf") if eth_gross_gain > 0 else 0.0
    )

    expectancy_usd = (sum(pnls) / len(pnls)) if pnls else 0.0
    expectancy_eth = (sum(eth_gains) / len(eth_gains)) if eth_gains else 0.0

    # Buy & HODL baseline: full modal di-convert ke ETH di bar warmup,
    # lalu HODL sampai akhir. Saldo USDC awal langsung pakai harga awal.
    hodl_price_start = (
        float(candles_1h[warmup_bars].close) if len(candles_1h) > warmup_bars else final_price
    )
    hodl_eth = initial_eth + costs.buy_eth_out(initial_usdc, hodl_price_start) if initial_usdc > 0 else initial_eth
    eth_growth = ((eth - initial_eth) / initial_eth * 100.0) if initial_eth > 0 else (
        # bila mulai 0 ETH, ukur sebagai % dari ETH yang akan didapat lewat HODL
        ((eth - hodl_eth) / hodl_eth * 100.0) if hodl_eth > 0 else 0.0
    )
    eth_vs_hodl = ((eth - hodl_eth) / hodl_eth * 100.0) if hodl_eth > 0 else 0.0

    res = SwingBacktestResult(
        initial_eth=initial_eth,
        initial_usdc=initial_usdc,
        final_eth=eth,
        final_usdc=usdc,
        final_value_usd=final_value,
        eth_growth_pct=eth_growth,
        eth_accumulated=eth - initial_eth,
        buy_and_hold_eth=hodl_eth,
        eth_growth_vs_hodl_pct=eth_vs_hodl,
        trades=len(journal),
        round_trips=len(rts),
        wins=wins,
        losses=losses,
        win_rate=win_rate,
        profit_factor=pf,
        eth_profit_factor=eth_pf,
        expectancy_usd=expectancy_usd,
        expectancy_eth=expectancy_eth,
        avg_buy_price=avg_buy_px,
        avg_sell_price=avg_sell_px,
        max_drawdown_pct=_max_drawdown_pct(equity_curve),
        sharpe_proxy=_sharpe_proxy(pnls),
        total_fees_usd=total_fees,
        bars_analyzed=bars_analyzed,
        trade_journal=journal,
        round_trip_journal=rts,
        equity_curve=equity_curve,
        blocked_reasons_count=blocked,
    )
    return res
