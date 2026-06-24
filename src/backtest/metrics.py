"""Performance metrics for backtest results.

Tujuan: memberikan gambaran realistis kualitas strategi, bukan sekadar PnL total.
Metrik PnL total saja menyesatkan — strategi bisa terlihat untung besar dengan
1 trade beruntung di antara 99 trade rugi.

Metrik yang dihitung:

- ``win_rate``: proporsi trade dengan PnL >= 0.
- ``avg_win`` / ``avg_loss``: rata-rata PnL trade menang/kalah (USD).
- ``profit_factor``: |sum(wins)| / |sum(losses)|. < 1 = strategi rugi.
  Aturan praktis: < 1.0 buang, 1.0–1.3 marginal, 1.3–2.0 oke, > 2.0 bagus.
- ``expectancy``: rata-rata PnL per trade (USD) — ini yang menentukan
  apakah strategi punya edge dalam jangka panjang.
- ``max_drawdown_pct``: penurunan terbesar dari peak ke trough dari equity.
- ``sharpe_proxy``: rata-rata return per trade / std dev return per trade.
  Bukan annualized — ini Sharpe-like sederhana untuk membandingkan run.
- ``total_fees_usd``: total biaya transaksi yang sudah dipotong, untuk
  audit seberapa besar biaya menggerogoti PnL kotor.

Catatan: metrik ini deskriptif. Strategi dengan profit factor 2.0 di
backtest pendek tetap bisa kalah live; jangan over-fit pada satu angka.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import mean, pstdev
from typing import List, Optional


@dataclass
class TradeRecord:
    """Catatan satu trade lengkap (open → close)."""

    entry_ts: int
    exit_ts: int
    entry_price: float
    exit_price: float
    size_eth: float
    pnl_usd: float
    fees_usd: float
    reason: str


@dataclass
class PerformanceMetrics:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    pnl_usd: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_proxy: float = 0.0
    total_fees_usd: float = 0.0
    final_equity: float = 0.0
    roi_pct: float = 0.0
    bars_analyzed: int = 0
    trades_per_100_bars: float = 0.0
    equity_curve: List[float] = field(default_factory=list)

    def summary_table(self) -> str:
        verdict = self._verdict()
        lines = [
            f"  Trades            : {self.trades}",
            f"  Win rate          : {self.win_rate*100:.1f}%  ({self.wins}W / {self.losses}L)",
            f"  PnL bersih        : ${self.pnl_usd:+,.2f}",
            f"  Total fees        : ${self.total_fees_usd:,.2f}",
            f"  Avg win           : ${self.avg_win:+,.2f}",
            f"  Avg loss          : ${self.avg_loss:+,.2f}",
            f"  Profit factor     : {self.profit_factor:.2f}",
            f"  Expectancy/trade  : ${self.expectancy:+,.2f}",
            f"  Max drawdown      : {self.max_drawdown_pct:.2f}%",
            f"  Sharpe proxy      : {self.sharpe_proxy:.2f}",
            f"  Trades / 100 bars : {self.trades_per_100_bars:.2f}",
            f"  Final equity      : ${self.final_equity:,.2f}",
            f"  ROI               : {self.roi_pct:+.2f}%",
            f"  Verdict           : {verdict}",
        ]
        return "\n".join(lines)

    def _verdict(self) -> str:
        if self.trades < 10:
            return "DATA TIDAK CUKUP (trades < 10) — tidak bisa disimpulkan"
        if self.profit_factor < 1.0 or self.expectancy <= 0:
            return "TIDAK ADA EDGE — strategi merugi setelah biaya"
        if self.profit_factor < 1.3:
            return "MARJINAL — edge tipis, sensitif terhadap perubahan biaya"
        if self.profit_factor < 2.0:
            return "OKE — ada indikasi edge, validasi dengan walk-forward"
        return "BAGUS DI BACKTEST — tetap waspada overfitting; butuh out-of-sample test"


def compute_metrics(
    trades: List[TradeRecord],
    equity_curve: List[float],
    start_equity: float,
    bars_analyzed: int,
) -> PerformanceMetrics:
    """Hitung semua metrik dari journal trade dan equity curve."""

    m = PerformanceMetrics(
        bars_analyzed=bars_analyzed,
        equity_curve=list(equity_curve),
    )

    if not trades:
        m.final_equity = equity_curve[-1] if equity_curve else start_equity
        m.roi_pct = (m.final_equity - start_equity) / start_equity * 100 if start_equity else 0.0
        m.max_drawdown_pct = _max_drawdown_pct(equity_curve)
        return m

    pnls = [t.pnl_usd for t in trades]
    wins = [p for p in pnls if p >= 0]
    losses = [p for p in pnls if p < 0]

    m.trades = len(trades)
    m.wins = len(wins)
    m.losses = len(losses)
    m.win_rate = m.wins / m.trades if m.trades else 0.0

    m.gross_profit = float(sum(wins))
    m.gross_loss = float(sum(losses))  # negatif
    m.pnl_usd = m.gross_profit + m.gross_loss
    m.total_fees_usd = float(sum(t.fees_usd for t in trades))

    m.avg_win = float(mean(wins)) if wins else 0.0
    m.avg_loss = float(mean(losses)) if losses else 0.0

    if m.gross_loss < 0:
        m.profit_factor = m.gross_profit / abs(m.gross_loss)
    else:
        # Tidak ada loss → profit factor "tak hingga". Pakai sentinel besar
        # agar tidak crash, tapi kasih warning di verdict via trades < 10.
        m.profit_factor = float("inf") if m.gross_profit > 0 else 0.0

    m.expectancy = m.pnl_usd / m.trades if m.trades else 0.0
    m.max_drawdown_pct = _max_drawdown_pct(equity_curve)
    m.sharpe_proxy = _sharpe_proxy(pnls)

    m.final_equity = equity_curve[-1] if equity_curve else start_equity + m.pnl_usd
    m.roi_pct = (m.final_equity - start_equity) / start_equity * 100 if start_equity else 0.0
    m.trades_per_100_bars = (m.trades / bars_analyzed * 100) if bars_analyzed else 0.0

    return m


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
    """Sharpe-like sederhana dari distribusi PnL per trade.

    Bukan annualized — dipakai untuk membandingkan run (mis. in-sample vs
    out-of-sample). Nilai > 1 wajar, > 2 bagus, < 0.5 berarti banyak noise.
    """
    if len(pnls) < 2:
        return 0.0
    mu = mean(pnls)
    sd = pstdev(pnls)
    if sd == 0 or math.isclose(sd, 0.0):
        return 0.0
    return float(mu / sd)


def compare_runs(label_a: str, m_a: PerformanceMetrics, label_b: str, m_b: PerformanceMetrics) -> str:
    """Render perbandingan dua run (mis. in-sample vs out-of-sample)."""

    def cell(v: float, fmt: str = "{:+.2f}") -> str:
        if v == float("inf"):
            return "  inf"
        return fmt.format(v)

    rows = [
        ("Trades", f"{m_a.trades}", f"{m_b.trades}"),
        ("Win rate %", f"{m_a.win_rate*100:.1f}", f"{m_b.win_rate*100:.1f}"),
        ("PnL $", cell(m_a.pnl_usd, "{:+,.0f}"), cell(m_b.pnl_usd, "{:+,.0f}")),
        ("Profit factor", cell(m_a.profit_factor), cell(m_b.profit_factor)),
        ("Expectancy $", cell(m_a.expectancy), cell(m_b.expectancy)),
        ("Max DD %", f"{m_a.max_drawdown_pct:.2f}", f"{m_b.max_drawdown_pct:.2f}"),
        ("Sharpe proxy", cell(m_a.sharpe_proxy), cell(m_b.sharpe_proxy)),
    ]
    width_metric = 16
    width_col = max(len(label_a), len(label_b), 12)
    header = f"  {'Metric':<{width_metric}}{label_a:>{width_col+2}}{label_b:>{width_col+2}}"
    sep = "  " + "-" * (width_metric + (width_col + 2) * 2)
    body = "\n".join(
        f"  {name:<{width_metric}}{a:>{width_col+2}}{b:>{width_col+2}}" for name, a, b in rows
    )
    return f"{header}\n{sep}\n{body}"


def degradation_warning(in_sample: PerformanceMetrics, out_sample: PerformanceMetrics) -> Optional[str]:
    """Deteksi tanda-tanda overfitting dari penurunan metrik OOS."""

    if out_sample.trades < 5:
        return "OOS terlalu sedikit trade (< 5) — tidak bisa disimpulkan."

    msgs: List[str] = []

    if in_sample.profit_factor != float("inf") and out_sample.profit_factor != float("inf"):
        if in_sample.profit_factor > 0 and out_sample.profit_factor < in_sample.profit_factor * 0.6:
            msgs.append(
                f"Profit factor turun > 40% ({in_sample.profit_factor:.2f} -> "
                f"{out_sample.profit_factor:.2f}): kemungkinan overfit."
            )

    if out_sample.expectancy <= 0 < in_sample.expectancy:
        msgs.append("Expectancy berbalik negatif di OOS: edge tidak bertahan.")

    if out_sample.max_drawdown_pct > in_sample.max_drawdown_pct * 1.5 and out_sample.max_drawdown_pct > 5:
        msgs.append(
            f"Max DD OOS naik tajam ({in_sample.max_drawdown_pct:.1f}% -> "
            f"{out_sample.max_drawdown_pct:.1f}%): risiko nyata lebih besar dari yang terlihat."
        )

    if not msgs:
        return None
    return " ".join(msgs)
