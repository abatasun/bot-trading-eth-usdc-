"""Phase 2 Evaluation Report Generator.

Menjawab secara otomatis 7 pertanyaan evaluasi dari NEXT_STEPS.md
berdasarkan data real dari log files bot yang berjalan selama Phase 1.

Pertanyaan yang dijawab:
  Q1. Berapa total ETH terkumpul (DCA + Swing)?
  Q2. Equity USD vs initial -- naik berapa %?
  Q3. Berapa kali Swing bot trade? (Target: 2-5x per bulan)
  Q4. Berapa kali filter (bull/btc) men-block SELL?
  Q5. Apakah ada pattern aneh (mis. always missing bottoms)?
  Q6. ETH price selama periode -- naik atau turun?
  Q7. Vs Buy & Hold simple -- outperform atau underperform?

Cara pakai:
    python -m src.reports.phase2_eval
    python -m src.reports.phase2_eval --json         # output JSON
    python -m src.reports.phase2_eval --save         # simpan ke logs/phase2_report.txt
    python -m src.reports.phase2_eval --dir /path    # custom base dir
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import textwrap
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────

# Konfigurasi modal awal sesuai NEXT_STEPS.md
INITIAL_DCA_USDC = 6300.0        # Modal DCA bot ($6300 → dari trade log: $200+$200+$500+$500+$500+$200+$500+$500 = $3100 deployed, sisa $3200 reserve)
INITIAL_SWING_ETH = 0.5          # 0.5 ETH awal
INITIAL_SWING_USDC = 2000.0      # $2000 USDC awal
PHASE1_START = "2026-05-10"      # Tanggal mulai Phase 1
PHASE2_DATE  = "2026-06-17"      # Tanggal evaluasi Phase 2


# ── Data loaders ───────────────────────────────────────────────────────────────

@dataclass
class TradeRow:
    """Satu baris dari trade log CSV."""
    ts: datetime
    action: str
    reason: str
    price: float
    eth_delta: float
    usdc_delta: float
    fee_usd: float
    eth_balance: float
    usdc_balance: float
    equity_usd: float
    raw: dict = field(default_factory=dict)


@dataclass
class MonitorRow:
    """Satu baris dari monitor_hourly.log."""
    ts: datetime
    eth_price: float
    dca_equity: float
    sw_equity: float
    sw_eth: float
    sw_usdc: float
    sw_rsi: float
    anomalies: int


@dataclass
class EventRow:
    """Satu baris dari events.csv."""
    ts: datetime
    level: str
    event: str
    detail: str


def _parse_dt(s: str) -> Optional[datetime]:
    """Parse datetime string dari berbagai format."""
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
    ):
        try:
            dt = datetime.strptime(s[:len(fmt) + 6], fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except (ValueError, TypeError):
            continue
    return None


def load_swing_trades(base_dir: Path) -> List[TradeRow]:
    """Load trades dari logs/swing_paper.csv."""
    path = base_dir / "logs" / "swing_paper.csv"
    if not path.exists():
        return []
    rows = []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts = _parse_dt(row.get("ts_utc", ""))
                if ts is None:
                    continue
                try:
                    rows.append(TradeRow(
                        ts=ts,
                        action=row.get("action", ""),
                        reason=row.get("reason", ""),
                        price=float(row.get("price", 0)),
                        eth_delta=float(row.get("eth_delta", "0").replace("+", "")),
                        usdc_delta=float(row.get("usdc_delta", 0)),
                        fee_usd=float(row.get("fee_usd", 0)),
                        eth_balance=float(row.get("eth_balance", 0)),
                        usdc_balance=float(row.get("usdc_balance", 0)),
                        equity_usd=float(row.get("equity_usd", 0)),
                        raw=dict(row),
                    ))
                except (ValueError, KeyError):
                    continue
    except Exception as e:
        logger.warning("Gagal load swing trades: %s", e)
    return rows


def load_dca_trades(base_dir: Path) -> List[TradeRow]:
    """Load trades dari logs/accumulator_paper.csv."""
    path = base_dir / "logs" / "accumulator_paper.csv"
    if not path.exists():
        return []
    rows = []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts = _parse_dt(row.get("ts_utc", ""))
                if ts is None:
                    continue
                try:
                    rows.append(TradeRow(
                        ts=ts,
                        action="BUY",
                        reason=row.get("reason", ""),
                        price=float(row.get("price", 0)),
                        eth_delta=float(row.get("eth_out", 0)),
                        usdc_delta=-float(row.get("usd_in", 0)),
                        fee_usd=float(row.get("fee_usd", 0)),
                        eth_balance=float(row.get("eth_balance", 0)),
                        usdc_balance=float(row.get("usdc_balance", 0)),
                        equity_usd=0.0,  # tidak ada di DCA CSV
                        raw=dict(row),
                    ))
                except (ValueError, KeyError):
                    continue
    except Exception as e:
        logger.warning("Gagal load DCA trades: %s", e)
    return rows


def load_monitor_log(base_dir: Path) -> List[MonitorRow]:
    """Load monitor_hourly.log — format pipe-separated."""
    path = base_dir / "logs" / "monitor_hourly.log"
    if not path.exists():
        return []

    rows = []
    pattern = re.compile(
        r"(?P<ts>\S+)\s+\|"
        r"\s+eth=\$(?P<eth_price>[\d.]+)\s+\|"
        r".+?dca_eq=\$(?P<dca_eq>[\d.]+)\s+\|"
        r".+?sw_eq=\$(?P<sw_eq>[\d.]+)\s+\|"
        r"\s+sw_pos=(?P<sw_eth>[\d.]+)E\+\$(?P<sw_usdc>[\d.]+)\s+\|"
        r"\s+sw_rsi=(?P<sw_rsi>[\d.]+)\s+\|"
        r"\s+anomalies=(?P<anomalies>\d+)"
    )
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = pattern.match(line.strip())
                if not m:
                    continue
                ts = _parse_dt(m.group("ts"))
                if ts is None:
                    continue
                try:
                    rows.append(MonitorRow(
                        ts=ts,
                        eth_price=float(m.group("eth_price")),
                        dca_equity=float(m.group("dca_eq")),
                        sw_equity=float(m.group("sw_eq")),
                        sw_eth=float(m.group("sw_eth")),
                        sw_usdc=float(m.group("sw_usdc")),
                        sw_rsi=float(m.group("sw_rsi")),
                        anomalies=int(m.group("anomalies")),
                    ))
                except (ValueError, AttributeError):
                    continue
    except Exception as e:
        logger.warning("Gagal load monitor log: %s", e)
    return rows


def load_events(base_dir: Path) -> List[EventRow]:
    """Load logs/events.csv."""
    path = base_dir / "logs" / "events.csv"
    if not path.exists():
        return []
    rows = []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts = _parse_dt(row.get("ts_utc", ""))
                if ts is None:
                    continue
                rows.append(EventRow(
                    ts=ts,
                    level=row.get("level", ""),
                    event=row.get("event", ""),
                    detail=row.get("detail", ""),
                ))
    except Exception as e:
        logger.warning("Gagal load events: %s", e)
    return rows


def load_swing_state(base_dir: Path) -> dict:
    """Load current swing bot state."""
    for p in [base_dir / "logs" / "swing_state.json", base_dir / "data" / "swing_state.json"]:
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


# ── Analytics ─────────────────────────────────────────────────────────────────

@dataclass
class Phase2Report:
    """Hasil evaluasi Phase 2."""

    # Q1: Total ETH
    swing_eth_start: float = 0.0
    swing_eth_current: float = 0.0
    dca_eth_acquired: float = 0.0
    total_eth_start: float = 0.0
    total_eth_current: float = 0.0
    total_eth_gain: float = 0.0
    total_eth_gain_pct: float = 0.0

    # Q2: Equity
    swing_equity_start: float = 0.0
    swing_equity_current: float = 0.0
    dca_equity_start: float = 0.0
    dca_equity_current: float = 0.0
    combined_equity_start: float = 0.0
    combined_equity_current: float = 0.0
    combined_equity_gain_pct: float = 0.0

    # Q3: Trade frequency
    swing_total_trades: int = 0
    swing_buy_trades: int = 0
    swing_sell_trades: int = 0
    dca_total_trades: int = 0
    period_days: float = 0.0
    swing_trades_per_month: float = 0.0
    target_trades_per_month_min: float = 2.0
    target_trades_per_month_max: float = 5.0

    # Q4: Filter blocking
    sell_blocks_from_reason: Dict[str, int] = field(default_factory=dict)
    total_sell_attempts_blocked: int = 0

    # Q5: Behavior patterns
    buy_prices: List[float] = field(default_factory=list)
    buy_rsi_from_reason: List[float] = field(default_factory=list)
    min_buy_price: float = 0.0
    max_buy_price: float = 0.0
    avg_buy_price: float = 0.0
    local_bottom_capture_pct: float = 0.0
    pattern_notes: List[str] = field(default_factory=list)

    # Q6: ETH price context
    eth_price_start: float = 0.0
    eth_price_current: float = 0.0
    eth_price_change_pct: float = 0.0
    eth_price_min: float = 0.0
    eth_price_max: float = 0.0
    eth_price_drawdown_pct: float = 0.0

    # Q7: vs Buy & Hold
    bnh_eth_at_start_price: float = 0.0
    bnh_return_pct: float = 0.0
    bot_vs_bnh_delta_pct: float = 0.0
    outperforms_bnh: bool = False

    # Uptime / Health
    total_errors: int = 0
    error_rate_per_day: float = 0.0
    anomaly_hours: int = 0
    uptime_pct: float = 100.0
    phase1_start_actual: Optional[str] = None
    phase1_end_actual: Optional[str] = None

    # Verdict
    verdict: str = "INSUFFICIENT_DATA"
    verdict_details: List[str] = field(default_factory=list)


def analyze(
    base_dir: Path,
    phase_start: Optional[datetime] = None,
) -> Phase2Report:
    """Jalankan analisis Phase 2 lengkap."""
    r = Phase2Report()

    # Load semua data
    swing_trades = load_swing_trades(base_dir)
    dca_trades = load_dca_trades(base_dir)
    monitor = load_monitor_log(base_dir)
    events = load_events(base_dir)
    swing_state = load_swing_state(base_dir)

    # Filter ke periode Phase 1 saja
    if phase_start is None:
        if monitor:
            phase_start = monitor[0].ts
        elif swing_trades:
            phase_start = swing_trades[0].ts
        else:
            phase_start = datetime(2026, 5, 10, tzinfo=timezone.utc)

    now = datetime.now(timezone.utc)
    period_seconds = (now - phase_start).total_seconds()
    r.period_days = period_seconds / 86400.0
    r.phase1_start_actual = phase_start.strftime("%Y-%m-%d")
    r.phase1_end_actual = now.strftime("%Y-%m-%d")

    # ── Q6: ETH Price ──────────────────────────────────────────────────────
    if monitor:
        r.eth_price_start = monitor[0].eth_price
        r.eth_price_current = monitor[-1].eth_price
        prices = [m.eth_price for m in monitor]
        r.eth_price_min = min(prices)
        r.eth_price_max = max(prices)
        r.eth_price_change_pct = (r.eth_price_current - r.eth_price_start) / r.eth_price_start * 100
        peak = r.eth_price_max
        trough_after_peak = min((p for p in prices if p <= peak), default=r.eth_price_current)
        r.eth_price_drawdown_pct = (peak - trough_after_peak) / peak * 100 if peak > 0 else 0.0
    elif swing_trades:
        r.eth_price_start = swing_trades[0].price
        r.eth_price_current = swing_trades[-1].price
        r.eth_price_change_pct = (r.eth_price_current - r.eth_price_start) / r.eth_price_start * 100

    # ── Q1: Total ETH Terkumpul ────────────────────────────────────────────
    r.swing_eth_start = INITIAL_SWING_ETH
    portfolio = swing_state.get("paper_portfolio", {})
    r.swing_eth_current = portfolio.get("eth", 0.0)

    # DCA ETH dari trade log
    if dca_trades:
        r.dca_eth_acquired = sum(t.eth_delta for t in dca_trades)
    else:
        r.dca_eth_acquired = 0.0

    r.total_eth_start = INITIAL_SWING_ETH + 0.0  # DCA mulai dari 0
    r.total_eth_current = r.swing_eth_current + r.dca_eth_acquired
    r.total_eth_gain = r.total_eth_current - r.total_eth_start
    r.total_eth_gain_pct = (
        r.total_eth_gain / r.total_eth_start * 100 if r.total_eth_start > 0 else 0.0
    )

    # ── Q2: Equity ─────────────────────────────────────────────────────────
    r.swing_equity_start = INITIAL_SWING_ETH * r.eth_price_start + INITIAL_SWING_USDC
    if monitor:
        r.swing_equity_current = monitor[-1].sw_equity
        # DCA equity = dca_eth * eth_price_current + usdc_balance
        last_dca_eth = dca_trades[-1].eth_balance if dca_trades else 0.0
        last_dca_usdc = dca_trades[-1].usdc_balance if dca_trades else INITIAL_DCA_USDC
        r.dca_equity_current = monitor[-1].dca_equity
    else:
        r.swing_equity_current = r.swing_eth_current * r.eth_price_current + portfolio.get("usdc", 0)
        r.dca_equity_current = 0.0

    r.dca_equity_start = INITIAL_DCA_USDC  # DCA mulai dari all-USDC
    r.combined_equity_start = r.swing_equity_start + r.dca_equity_start
    r.combined_equity_current = r.swing_equity_current + r.dca_equity_current
    if r.combined_equity_start > 0:
        r.combined_equity_gain_pct = (
            (r.combined_equity_current - r.combined_equity_start) / r.combined_equity_start * 100
        )

    # ── Q3: Trade Frequency ────────────────────────────────────────────────
    r.swing_total_trades = len(swing_trades)
    r.swing_buy_trades = sum(1 for t in swing_trades if t.action == "BUY")
    r.swing_sell_trades = sum(1 for t in swing_trades if t.action == "SELL")
    r.dca_total_trades = len(dca_trades)

    if r.period_days > 0:
        r.swing_trades_per_month = r.swing_buy_trades / (r.period_days / 30.0)

    # ── Q4: Filter Blocking ────────────────────────────────────────────────
    # Cari keyword di events.csv dan swing reason
    sell_block_keywords = {
        "bull_block": ["bull_block", "bull_throttle"],
        "btc_overbought": ["btc_overbought", "btc_block", "btc_rsi"],
        "ema_gate": ["ema_gate", "ema_block"],
        "atr_spike": ["atr_spike", "atr_block"],
        "cooldown": ["cooldown"],
        "emergency": ["emergency"],
    }

    block_counts: Dict[str, int] = {k: 0 for k in sell_block_keywords}

    # Dari events.csv
    for ev in events:
        detail_lower = ev.detail.lower()
        event_lower = ev.event.lower()
        for bname, keywords in sell_block_keywords.items():
            if any(kw in detail_lower or kw in event_lower for kw in keywords):
                block_counts[bname] += 1

    # Dari swing trades reason (kadang ada info SELL yang di-block dalam reason BUY)
    for t in swing_trades:
        reason_lower = t.reason.lower()
        for bname, keywords in sell_block_keywords.items():
            if any(kw in reason_lower for kw in keywords):
                block_counts[bname] += 1

    r.sell_blocks_from_reason = {k: v for k, v in block_counts.items() if v > 0}
    r.total_sell_attempts_blocked = sum(block_counts.values())

    # ── Q5: Pattern Analysis ───────────────────────────────────────────────
    r.buy_prices = [t.price for t in swing_trades if t.action == "BUY"]

    if r.buy_prices:
        r.min_buy_price = min(r.buy_prices)
        r.max_buy_price = max(r.buy_prices)
        r.avg_buy_price = sum(r.buy_prices) / len(r.buy_prices)

        # Apakah bot capture bottom? Bandingkan avg buy price vs ETH min price
        if r.eth_price_min > 0:
            r.local_bottom_capture_pct = (
                (r.eth_price_min / r.avg_buy_price) * 100
            )  # >100% berarti avg buy di atas bottom

        # RSI dari reason string
        for t in swing_trades:
            m = re.search(r"RSI\s+([\d.]+)", t.reason)
            if m:
                r.buy_rsi_from_reason.append(float(m.group(1)))

    # Pattern notes
    if r.swing_sell_trades == 0:
        r.pattern_notes.append(
            "Bot belum pernah SELL — wajar jika harga turun sejak Phase 1 start "
            "(swing accumulator memang dirancang akumulasi, bukan scalp)"
        )

    if r.buy_prices and r.eth_price_min > 0:
        spread = (r.avg_buy_price - r.eth_price_min) / r.eth_price_min * 100
        if spread > 10:
            r.pattern_notes.append(
                f"Avg BUY price (${r.avg_buy_price:.0f}) {spread:.1f}% di atas "
                f"price minimum (${r.eth_price_min:.0f}) — ada bottom yang terlewat"
            )
        else:
            r.pattern_notes.append(
                f"Avg BUY price (${r.avg_buy_price:.0f}) dekat dengan minimum "
                f"(${r.eth_price_min:.0f}) — timing akumulasi OK"
            )

    if monitor:
        anomaly_rows = [m for m in monitor if m.anomalies > 0]
        r.anomaly_hours = len(anomaly_rows)
        total_hours = len(monitor)
        if total_hours > 0:
            uptime = (total_hours - r.anomaly_hours) / total_hours * 100
            r.uptime_pct = max(0.0, uptime)

        # Price stale check: banyak monitor rows dengan eth_price sama → frozen price
        if len(monitor) >= 10:
            price_changes = sum(
                1 for i in range(1, len(monitor))
                if abs(monitor[i].eth_price - monitor[i - 1].eth_price) > 0.01
            )
            if price_changes < len(monitor) * 0.05:
                r.pattern_notes.append(
                    "⚠️ Banyak jam dengan harga ETH tidak berubah di monitor log — "
                    "kemungkinan ada periode downtime bot atau frozen price feed"
                )

    # ── Error Analysis ─────────────────────────────────────────────────────
    r.total_errors = sum(1 for e in events if e.level == "ERROR")
    if r.period_days > 0:
        r.error_rate_per_day = r.total_errors / r.period_days

    # Error breakdown
    gecko_errors = sum(1 for e in events if "geckoterminal" in e.detail.lower())
    coingecko_errors = sum(1 for e in events if "coingecko" in e.detail.lower())
    if gecko_errors > 50:
        r.pattern_notes.append(
            f"GeckoTerminal: {gecko_errors} errors — provider ini tidak reliabel. "
            "Circuit breaker sudah diimplementasi untuk prevent ini."
        )
    if coingecko_errors > 50:
        r.pattern_notes.append(
            f"CoinGecko 429 rate-limit: {coingecko_errors} errors — "
            "API ini rate-limited, perlu migrasi ke GeckoTerminal atau Binance OHLCV."
        )

    # ── Q7: vs Buy & Hold ─────────────────────────────────────────────────
    if r.eth_price_start > 0 and r.eth_price_current > 0:
        # Buy & Hold: invest semua modal di ETH harga start
        total_initial_usd = r.combined_equity_start
        bnh_eth = total_initial_usd / r.eth_price_start
        r.bnh_eth_at_start_price = bnh_eth
        bnh_equity_now = bnh_eth * r.eth_price_current
        r.bnh_return_pct = (bnh_equity_now - total_initial_usd) / total_initial_usd * 100
        r.bot_vs_bnh_delta_pct = r.combined_equity_gain_pct - r.bnh_return_pct
        r.outperforms_bnh = r.bot_vs_bnh_delta_pct > 0

    # ── Verdict ────────────────────────────────────────────────────────────
    if r.period_days < 7:
        r.verdict = "TOO_EARLY"
        r.verdict_details.append("Data kurang dari 7 hari — terlalu dini untuk evaluasi")
    else:
        issues = []
        positives = []

        if r.combined_equity_gain_pct > 0:
            positives.append(f"Equity naik +{r.combined_equity_gain_pct:.1f}%")
        else:
            issues.append(f"Equity turun {r.combined_equity_gain_pct:.1f}%")

        if r.swing_buy_trades >= 2:
            positives.append(f"Swing bot trade {r.swing_buy_trades}x BUY — menunjukkan aktivitas")
        else:
            issues.append(f"Swing bot hanya {r.swing_buy_trades}x BUY — kurang aktif")

        if r.outperforms_bnh:
            positives.append(f"Outperform Buy&Hold sebesar +{r.bot_vs_bnh_delta_pct:.1f}pp")
        else:
            issues.append(
                f"Underperform Buy&Hold sebesar {abs(r.bot_vs_bnh_delta_pct):.1f}pp "
                f"(BnH: {r.bnh_return_pct:+.1f}% vs Bot: {r.combined_equity_gain_pct:+.1f}%)"
            )

        if r.total_errors > 500:
            issues.append(f"Error rate tinggi: {r.error_rate_per_day:.0f}/hari")
        else:
            positives.append(f"Error rate OK: {r.total_errors} total ({r.error_rate_per_day:.1f}/hari)")

        r.verdict_details = positives + [f"⚠️ {i}" for i in issues]

        if len(issues) == 0:
            r.verdict = "PASS_CONFIDENT"
        elif len(issues) <= 1:
            r.verdict = "PASS_WITH_NOTES"
        elif r.combined_equity_gain_pct < -15:
            r.verdict = "FAIL_SIGNIFICANT"
        else:
            r.verdict = "INVESTIGATE"

    return r


# ── Formatters ────────────────────────────────────────────────────────────────

def format_text_report(r: Phase2Report, period_name: str = "Phase 1") -> str:
    """Format laporan evaluasi sebagai plain text."""
    sep = "═" * 68
    sub = "─" * 68

    verdict_map = {
        "PASS_CONFIDENT": "✅ PASS — Lanjut ke Phase 3 dengan confidence tinggi",
        "PASS_WITH_NOTES": "⚠️  PASS WITH NOTES — Lanjut ke Phase 3, perhatikan catatan",
        "INVESTIGATE":    "🔍 INVESTIGATE — Teliti penyebab sebelum Phase 3",
        "FAIL_SIGNIFICANT": "❌ FAIL — Jangan live mode dulu, debug terlebih dahulu",
        "TOO_EARLY":      "⏳ TOO EARLY — Data belum cukup, jalankan lebih lama",
        "INSUFFICIENT_DATA": "❓ DATA KURANG — Log files tidak ditemukan",
    }

    lines = [
        "",
        sep,
        f"  🤖 PHASE 2 EVALUATION REPORT — ETH/USDC BASE BOT",
        f"  Period: {r.phase1_start_actual} → {r.phase1_end_actual} ({r.period_days:.1f} hari)",
        sep,
        "",
        f"  VERDICT: {verdict_map.get(r.verdict, r.verdict)}",
        "",
    ]

    if r.verdict_details:
        lines.append(f"  Detail:")
        for d in r.verdict_details:
            lines.append(f"    • {d}")
        lines.append("")

    lines += [
        sub,
        "  Q1. TOTAL ETH TERKUMPUL",
        sub,
        f"  Swing Bot:",
        f"    Awal : {r.swing_eth_start:.4f} ETH",
        f"    Akhir: {r.swing_eth_current:.4f} ETH  ({r.swing_eth_current - r.swing_eth_start:+.4f} ETH)",
        f"  DCA Bot:",
        f"    ETH dibeli: {r.dca_eth_acquired:.4f} ETH",
        f"",
        f"  TOTAL ETH: {r.total_eth_start:.4f} → {r.total_eth_current:.4f} ETH",
        f"  GAIN    : {r.total_eth_gain:+.4f} ETH ({r.total_eth_gain_pct:+.1f}%)",
        "",
        sub,
        "  Q2. EQUITY USD",
        sub,
        f"  Swing: ${r.swing_equity_start:,.2f} → ${r.swing_equity_current:,.2f}",
        f"  DCA  : ${r.dca_equity_start:,.2f} → ${r.dca_equity_current:,.2f}",
        f"  {'─'*40}",
        f"  COMBINED: ${r.combined_equity_start:,.2f} → ${r.combined_equity_current:,.2f}",
        f"  RETURN  : {r.combined_equity_gain_pct:+.2f}%",
        "",
        sub,
        "  Q3. FREKUENSI TRADE SWING BOT",
        sub,
        f"  Total trades : {r.swing_total_trades} (BUY: {r.swing_buy_trades}, SELL: {r.swing_sell_trades})",
        f"  DCA trades   : {r.dca_total_trades}",
        f"  Trades/bulan : {r.swing_trades_per_month:.1f}",
        f"  Target       : {r.target_trades_per_month_min:.0f}–{r.target_trades_per_month_max:.0f}/bulan",
    ]

    if r.swing_trades_per_month < r.target_trades_per_month_min:
        lines.append(f"  Status: ⚠️  DI BAWAH TARGET (mungkin karena periode pendek / harga sideways)")
    elif r.swing_trades_per_month > r.target_trades_per_month_max:
        lines.append(f"  Status: ⚠️  DI ATAS TARGET (over-trading? cek reason)")
    else:
        lines.append(f"  Status: ✅  DALAM TARGET")

    lines += [
        "",
        sub,
        "  Q4. FILTER BLOCKING",
        sub,
    ]

    if r.sell_blocks_from_reason:
        for fname, count in sorted(r.sell_blocks_from_reason.items(), key=lambda x: -x[1]):
            lines.append(f"  {fname:30s}: {count:4d}x")
        lines.append(f"  {'─'*40}")
        lines.append(f"  Total blocks terdeteksi: {r.total_sell_attempts_blocked}")
        lines.append(f"  {'(Catatan: jumlah ini dari events.csv; filter non-SELL juga terhitung)'}")
    else:
        lines.append("  Tidak ada data filter blocking (events.csv mungkin tidak ada)")

    lines += [
        "",
        sub,
        "  Q5. PATTERN ANALYSIS",
        sub,
    ]

    if r.buy_prices:
        lines += [
            f"  Harga BUY: min=${r.min_buy_price:.2f} avg=${r.avg_buy_price:.2f} max=${r.max_buy_price:.2f}",
        ]
        if r.buy_rsi_from_reason:
            avg_rsi = sum(r.buy_rsi_from_reason) / len(r.buy_rsi_from_reason)
            lines.append(f"  RSI saat BUY: avg={avg_rsi:.1f} (dari {len(r.buy_rsi_from_reason)} trade)")
        if r.eth_price_min > 0:
            lines.append(f"  Bottom capture: avg BUY = {r.local_bottom_capture_pct:.1f}% dari ETH minimum")
    else:
        lines.append("  Tidak ada data trades")

    for note in r.pattern_notes:
        lines.append(f"  → {note}")

    lines += [
        "",
        sub,
        "  Q6. ETH PRICE CONTEXT",
        sub,
        f"  Start   : ${r.eth_price_start:,.2f}",
        f"  Current : ${r.eth_price_current:,.2f}",
        f"  Min     : ${r.eth_price_min:,.2f}",
        f"  Max     : ${r.eth_price_max:,.2f}",
        f"  Change  : {r.eth_price_change_pct:+.2f}%",
        f"  Max drawdown dari peak: {r.eth_price_drawdown_pct:.1f}%",
        "",
        sub,
        "  Q7. VS BUY & HOLD",
        sub,
        f"  Scenario: Invest ${r.combined_equity_start:,.0f} semua di ETH @ ${r.eth_price_start:,.0f}",
        f"  BnH ETH yang bisa dibeli: {r.bnh_eth_at_start_price:.4f} ETH",
        f"  BnH return    : {r.bnh_return_pct:+.2f}%",
        f"  Bot return    : {r.combined_equity_gain_pct:+.2f}%",
        f"  Delta (bot-BnH): {r.bot_vs_bnh_delta_pct:+.2f}pp",
        f"  Verdict: {'✅ BOT OUTPERFORM' if r.outperforms_bnh else '⚠️  BUY & HOLD OUTPERFORM'}",
        "",
        sub,
        "  HEALTH METRICS",
        sub,
        f"  Total errors    : {r.total_errors} ({r.error_rate_per_day:.1f}/hari)",
        f"  Anomaly hours   : {r.anomaly_hours} jam",
        f"  Monitor uptime  : {r.uptime_pct:.1f}%",
        "",
        sep,
        f"  Laporan dibuat: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        sep,
        "",
    ]

    return "\n".join(lines)


def format_json_report(r: Phase2Report) -> str:
    """Format laporan sebagai JSON."""
    data = {
        "period": {
            "start": r.phase1_start_actual,
            "end": r.phase1_end_actual,
            "days": round(r.period_days, 1),
        },
        "verdict": r.verdict,
        "verdict_details": r.verdict_details,
        "q1_eth_accumulated": {
            "swing_eth_start": r.swing_eth_start,
            "swing_eth_current": r.swing_eth_current,
            "dca_eth_acquired": r.dca_eth_acquired,
            "total_eth_gain": r.total_eth_gain,
            "total_eth_gain_pct": r.total_eth_gain_pct,
        },
        "q2_equity": {
            "swing_start_usd": r.swing_equity_start,
            "swing_current_usd": r.swing_equity_current,
            "dca_start_usd": r.dca_equity_start,
            "dca_current_usd": r.dca_equity_current,
            "combined_return_pct": r.combined_equity_gain_pct,
        },
        "q3_trade_frequency": {
            "swing_total_trades": r.swing_total_trades,
            "swing_buy_trades": r.swing_buy_trades,
            "swing_sell_trades": r.swing_sell_trades,
            "dca_trades": r.dca_total_trades,
            "swing_trades_per_month": round(r.swing_trades_per_month, 1),
            "target_min": r.target_trades_per_month_min,
            "target_max": r.target_trades_per_month_max,
        },
        "q4_filter_blocking": {
            "blocks_by_type": r.sell_blocks_from_reason,
            "total_detected": r.total_sell_attempts_blocked,
        },
        "q5_patterns": {
            "avg_buy_price": r.avg_buy_price,
            "min_buy_price": r.min_buy_price,
            "max_buy_price": r.max_buy_price,
            "avg_buy_rsi": (
                round(sum(r.buy_rsi_from_reason) / len(r.buy_rsi_from_reason), 1)
                if r.buy_rsi_from_reason else None
            ),
            "notes": r.pattern_notes,
        },
        "q6_eth_price": {
            "start": r.eth_price_start,
            "current": r.eth_price_current,
            "min": r.eth_price_min,
            "max": r.eth_price_max,
            "change_pct": r.eth_price_change_pct,
            "max_drawdown_pct": r.eth_price_drawdown_pct,
        },
        "q7_vs_buy_and_hold": {
            "bnh_return_pct": r.bnh_return_pct,
            "bot_return_pct": r.combined_equity_gain_pct,
            "delta_pp": r.bot_vs_bnh_delta_pct,
            "outperforms": r.outperforms_bnh,
        },
        "health": {
            "total_errors": r.total_errors,
            "error_rate_per_day": r.error_rate_per_day,
            "anomaly_hours": r.anomaly_hours,
            "uptime_pct": r.uptime_pct,
        },
        "generated_at": datetime.now().isoformat(),
    }
    return json.dumps(data, indent=2, ensure_ascii=False)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Phase 2 Evaluation Report — ETH/USDC Base Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
        Contoh:
          python -m src.reports.phase2_eval
          python -m src.reports.phase2_eval --save
          python -m src.reports.phase2_eval --json
          python -m src.reports.phase2_eval --dir /path/to/bot --save
        """),
    )
    parser.add_argument(
        "--dir", default=".", metavar="PATH",
        help="Base directory project (default: cwd)"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Output JSON (untuk scripting)"
    )
    parser.add_argument(
        "--save", action="store_true",
        help="Simpan laporan ke logs/phase2_report.txt"
    )
    parser.add_argument(
        "--phase-start", metavar="YYYY-MM-DD",
        help="Override tanggal mulai Phase 1 (default: auto dari log)"
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    base_dir = Path(args.dir).resolve()

    phase_start = None
    if args.phase_start:
        try:
            phase_start = datetime.strptime(args.phase_start, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            print(f"ERROR: Format tanggal tidak valid: {args.phase_start} (gunakan YYYY-MM-DD)")
            return 1

    report = analyze(base_dir, phase_start=phase_start)

    if args.json:
        output = format_json_report(report)
    else:
        output = format_text_report(report)

    print(output)

    if args.save and not args.json:
        save_path = base_dir / "logs" / "phase2_report.txt"
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(output, encoding="utf-8")
        print(f"\nLaporan disimpan ke: {save_path}")

    elif args.save and args.json:
        save_path = base_dir / "logs" / "phase2_report.json"
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(output, encoding="utf-8")
        print(f"\nJSON disimpan ke: {save_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
