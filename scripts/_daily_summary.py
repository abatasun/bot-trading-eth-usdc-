"""Ringkasan harian swing bot - kirim ke Telegram.

Pakai:
    python _daily_summary.py            # kirim sekarang
    python _daily_summary.py --dry      # cetak ke layar saja, tidak kirim TG

Schedulable via Task Scheduler Windows untuk run sekali/sehari.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

import aiohttp

from src.config import load_settings
from src.infra.telegram import TelegramNotifier

ROOT = Path(__file__).parent
SWING_LOG = ROOT / "logs" / "swing_paper.csv"
SWING_STATE = ROOT / "logs" / "swing_state.json"
ACCUM_LOG = ROOT / "logs" / "accumulator_paper.csv"
ACCUM_STATE = ROOT / "logs" / "accumulator_state.json"
SNAPSHOT_LOG = ROOT / "logs" / "triggers_snapshot.csv"
GRID_STATE = ROOT / "logs" / "grid_state.json"
GRID_LOG = ROOT / "logs" / "grid_trades.csv"
TOP_STATE = ROOT / "data" / "top_detector_state.json"
BOTTOM_STATE = ROOT / "logs" / "bottom_detector_state.json"
AI_AGENT_STATE = ROOT / "logs" / "ai_agent_paper.json"


def _read_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_csv_rows(p: Path) -> list[dict]:
    if not p.exists():
        return []
    try:
        with p.open("r", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def _last_n_hours(rows: list[dict], hours: int, ts_field: str = "ts_utc") -> list[dict]:
    if not rows:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for r in rows:
        try:
            ts = datetime.fromisoformat(r[ts_field].replace("Z", "+00:00"))
            if ts >= cutoff:
                out.append(r)
        except Exception:
            continue
    return out


def _swing_block(last_price: float) -> list[str]:
    """Build report block untuk swing bot."""
    lines = ["━━━ 💼 SWING ACCUMULATOR ━━━"]
    state = _read_state(SWING_STATE)
    trades_24 = _last_n_hours(_read_csv_rows(SWING_LOG), 24, "ts_utc")
    total_trades = len(_read_csv_rows(SWING_LOG))

    if not state or "paper_portfolio" not in state:
        lines.append("  (state belum tersedia)")
        return lines

    pp = state["paper_portfolio"]
    eth = float(pp.get("eth", 0))
    usdc = float(pp.get("usdc", 0))
    start_eth = float(pp.get("start_eth", 0))
    start_usdc = float(pp.get("start_usdc", 0))
    equity = eth * last_price + usdc
    start_equity = start_eth * last_price + start_usdc

    # ETH growth (metrik utama)
    eth_growth = ((eth - start_eth) / start_eth * 100) if start_eth > 0 else 0
    # HODL comparison: kalau semua modal dibelikan ETH di awal
    hodl_eth = start_eth + (start_usdc / last_price) if last_price > 0 else start_eth

    lines.append(f"  ETH     : {eth:.6f}  (awal {start_eth:.6f})")
    lines.append(f"  USDC    : ${usdc:,.2f}  (awal ${start_usdc:,.2f})")
    lines.append(f"  Equity  : ${equity:,.2f}")
    lines.append(f"  ─────────────────────────")
    lines.append(f"  📈 ETH growth : {eth_growth:+.2f}%  ({eth - start_eth:+.6f} ETH)")
    if start_equity > 0:
        usd_ret = (equity / start_equity - 1) * 100
        lines.append(f"  💵 USD return : {usd_ret:+.2f}%")
    lines.append(f"  🏦 vs HODL    : {eth:.6f} vs {hodl_eth:.6f} ({(eth/hodl_eth-1)*100:+.1f}%)")

    # State info
    ps = state.get("policy_state") or {}
    if ps.get("emergency_stopped"):
        lines.append(f"  ⛔ EMERGENCY STOP: {ps.get('emergency_reason', '')}")
    peak = ps.get("equity_peak_usd") or 0
    if peak > 0 and equity > 0:
        dd = (1 - equity / peak) * 100
        lines.append(f"  📉 Drawdown   : {dd:.1f}% (peak ${peak:,.0f})")

    rsi = ps.get("last_rsi")
    if rsi is not None:
        lines.append(f"  RSI terakhir  : {rsi:.1f}")

    lines.append(f"  Trades  : {len(trades_24)} hari ini / {total_trades} total")
    lines.append(f"  Sell tranches : {ps.get('sell_tranches_used', 0)} | Buy: {ps.get('buy_tranches_used', 0)} | Shallow: {ps.get('shallow_tranches_used', 0)}")

    if trades_24:
        lines.append(f"  Aksi hari ini:")
        for t in trades_24[-5:]:
            ts = t.get("ts_utc", "?")[:16].replace("T", " ")
            action = t.get("action", "?")
            reason = t.get("reason", "?")[:35]
            price = t.get("price", "?")
            lines.append(f"    {action} @ ${price} — {reason}")

    return lines


def _dca_block(last_price: float) -> list[str]:
    """Build report block untuk DCA bot."""
    lines = ["━━━ 🔄 DCA ACCUMULATOR ━━━"]
    state = _read_state(ACCUM_STATE)
    trades_24 = _last_n_hours(_read_csv_rows(ACCUM_LOG), 24, "ts_utc")
    total_trades = len(_read_csv_rows(ACCUM_LOG))

    if not state or "paper_portfolio" not in state:
        lines.append("  (state belum tersedia)")
        return lines

    pp = state["paper_portfolio"]
    eth = float(pp.get("eth", 0))
    usdc = float(pp.get("usdc", 0))
    start_usdc = float(pp.get("start_usdc", 0))
    equity = eth * last_price + usdc
    invested = start_usdc - usdc  # total USD yang sudah dibelanjakan

    lines.append(f"  ETH     : {eth:.6f}")
    lines.append(f"  USDC    : ${usdc:,.2f}  (awal ${start_usdc:,.2f})")
    lines.append(f"  Equity  : ${equity:,.2f}")
    lines.append(f"  ─────────────────────────")
    lines.append(f"  💰 Invested   : ${invested:,.2f}")
    if invested > 0:
        avg_cost = invested / eth if eth > 0 else 0
        pnl_pct = (last_price / avg_cost - 1) * 100 if avg_cost > 0 else 0
        lines.append(f"  📊 Avg cost   : ${avg_cost:,.2f}")
        lines.append(f"  📈 Unrealized : {pnl_pct:+.1f}% (vs avg cost)")
    lines.append(f"  Trades  : {len(trades_24)} hari ini / {total_trades} total")

    if trades_24:
        lines.append(f"  Aksi hari ini:")
        for t in trades_24[-3:]:
            reason = t.get("reason", "?")
            price = t.get("price", "?")
            usd = t.get("usd_in", "?")
            eth_out = t.get("eth_out", "?")
            lines.append(f"    {reason} ${usd} @ ${price} → {eth_out} ETH")

    return lines


def _grid_block(last_price: float) -> list[str]:
    """Build report block untuk grid bot."""
    lines = ["━━━ 📊 GRID BOT ━━━"]
    state = _read_state(GRID_STATE)
    trades_24 = _last_n_hours(_read_csv_rows(GRID_LOG), 24, "ts_utc")

    if not state:
        lines.append("  (state belum tersedia)")
        return lines

    eth = float(state.get("eth_balance", 0))
    usdc = float(state.get("usdc_balance", 0))
    start_usdc = float(state.get("start_usdc", 0))
    total_trades = int(state.get("total_trades", 0))
    profit = float(state.get("total_profit_usdc", 0))
    is_active = state.get("is_active", False)
    regime = state.get("last_regime", "unknown")
    equity = eth * last_price + usdc

    status_emoji = "🟢" if is_active else "🔴"
    lines.append(f"  Status  : {status_emoji} {'ACTIVE' if is_active else 'PAUSED'}")
    lines.append(f"  Regime  : {regime}")
    lines.append(f"  ETH     : {eth:.6f}")
    lines.append(f"  USDC    : ${usdc:,.2f}  (awal ${start_usdc:,.2f})")
    lines.append(f"  Equity  : ${equity:,.2f}")
    lines.append(f"  ─────────────────────────")
    lines.append(f"  💰 Profit     : ${profit:+,.2f}")
    lines.append(f"  Trades  : {len(trades_24)} hari ini / {total_trades} total")

    if trades_24:
        lines.append(f"  Aksi hari ini:")
        for t in trades_24[-5:]:
            action = t.get("action", "?")
            price = t.get("price", "?")
            amount = t.get("amount", "?")
            lines.append(f"    {action} {amount} ETH @ ${price}")

    return lines


def _top_detector_block() -> list[str]:
    """Build report block untuk top detector."""
    lines = ["━━━ 🔴 TOP DETECTOR ━━━"]
    state = _read_state(TOP_STATE)

    if not state:
        lines.append("  (state belum tersedia)")
        return lines

    last_updated = state.get("last_updated", "?")
    assets = state.get("assets", {})

    # Find assets with non-zero scores
    active_alerts = []
    watch_list = []
    for symbol, data in assets.items():
        score = float(data.get("score", 0))
        tier = data.get("tier", "none")
        if tier != "none":
            active_alerts.append((symbol, score, tier))
        elif score > 0:
            watch_list.append((symbol, score))

    lines.append(f"  Last eval : {last_updated[:16]}")
    lines.append(f"  Assets    : {len(assets)}")

    if active_alerts:
        lines.append(f"  ⚠️ ACTIVE ALERTS:")
        for sym, score, tier in sorted(active_alerts, key=lambda x: -x[1]):
            lines.append(f"    {sym}: score={score:.3f} tier={tier.upper()}")
    else:
        lines.append(f"  ✅ No active alerts")

    if watch_list:
        lines.append(f"  👀 Watch list:")
        for sym, score in sorted(watch_list, key=lambda x: -x[1]):
            lines.append(f"    {sym}: score={score:.3f}")

    return lines


def _bottom_detector_block() -> list[str]:
    """Build report block untuk bottom detector."""
    lines = ["━━━ 🟢 BOTTOM DETECTOR ━━━"]
    state = _read_state(BOTTOM_STATE)

    if not state:
        lines.append("  (state belum tersedia)")
        return lines

    score = float(state.get("confluence_score", 0))
    is_buy = state.get("is_buy_active", False)
    updated = state.get("updated_at", "?")
    signals = state.get("signal_active", {})

    lines.append(f"  Last eval : {updated[:16] if len(updated) > 16 else updated}")
    lines.append(f"  Score     : {score:.3f}")
    lines.append(f"  Buy active: {'YES ✅' if is_buy else 'No'}")

    active_signals = [k for k, v in signals.items() if v]
    if active_signals:
        lines.append(f"  Signals   : {', '.join(active_signals)}")
    else:
        lines.append(f"  Signals   : none active")

    return lines


def _ai_agent_block() -> list[str]:
    """Build report block untuk AI agent."""
    lines = ["━━━ 🤖 AI AGENT ━━━"]
    state = _read_state(AI_AGENT_STATE)

    if not state:
        lines.append("  Mode: ADVISORY (paper $1,000)")
        lines.append("  (no trades yet)")
        return lines

    trades = int(state.get("total_trades", 0))
    pnl = float(state.get("pnl_usd", 0))
    lines.append(f"  Mode    : ADVISORY")
    lines.append(f"  Trades  : {trades}")
    lines.append(f"  PnL     : ${pnl:+,.2f}")

    return lines


def build_summary() -> str:
    now = datetime.now(timezone.utc)
    snaps = _read_csv_rows(SNAPSHOT_LOG)
    last_price = float(snaps[-1]["price"]) if snaps else 0.0

    lines = [
        f"📊 DAILY SUMMARY",
        f"📅 {now.strftime('%Y-%m-%d %H:%M UTC')}",
        f"💲 ETH: ${last_price:,.2f}",
        "",
    ]

    # SWING
    lines.extend(_swing_block(last_price))
    lines.append("")

    # GRID
    lines.extend(_grid_block(last_price))
    lines.append("")

    # TOP DETECTOR
    lines.extend(_top_detector_block())
    lines.append("")

    # BOTTOM DETECTOR
    lines.extend(_bottom_detector_block())
    lines.append("")

    # AI AGENT
    lines.extend(_ai_agent_block())
    lines.append("")

    # DCA
    lines.extend(_dca_block(last_price))
    lines.append("")

    # Head-to-head
    swing = _read_state(SWING_STATE)
    accum = _read_state(ACCUM_STATE)
    if swing and accum and last_price > 0:
        sw = swing.get("paper_portfolio") or {}
        ac = accum.get("paper_portfolio") or {}
        eth_swing = float(sw.get("eth", 0))
        eth_accum = float(ac.get("eth", 0))
        eq_swing = eth_swing * last_price + float(sw.get("usdc", 0))
        eq_accum = eth_accum * last_price + float(ac.get("usdc", 0))

        lines.append("━━━ 🥊 HEAD-TO-HEAD ━━━")
        winner_eth = "SWING" if eth_swing > eth_accum else "DCA"
        winner_usd = "SWING" if eq_swing > eq_accum else "DCA"
        lines.append(f"  ETH: Swing {eth_swing:.6f} vs DCA {eth_accum:.6f} → {winner_eth} wins ({eth_swing-eth_accum:+.6f})")
        lines.append(f"  USD: Swing ${eq_swing:,.2f} vs DCA ${eq_accum:,.2f} → {winner_usd} wins (${eq_swing-eq_accum:+,.2f})")

        # vs HODL (semua modal jadi ETH di awal)
        sw_start_eth = float(sw.get("start_eth", 0))
        sw_start_usdc = float(sw.get("start_usdc", 0))
        hodl_eth = sw_start_eth + (sw_start_usdc / last_price) if last_price > 0 else sw_start_eth
        lines.append(f"  HODL: {hodl_eth:.6f} ETH (benchmark)")
        lines.append("")

    # Market 24h
    snaps_24 = _last_n_hours(snaps, 24, "ts_utc")
    if snaps_24:
        prices = [float(s["price"]) for s in snaps_24]
        rsis = [float(s["rsi_1h"]) for s in snaps_24]
        trends = [s.get("trend_4h", "?") for s in snaps_24]
        current_trend = trends[-1] if trends else "?"

        lines.append("━━━ 📉 MARKET 24H ━━━")
        lines.append(f"  Range   : ${min(prices):,.2f} — ${max(prices):,.2f}")
        chg = (prices[-1] / prices[0] - 1) * 100 if prices[0] > 0 else 0
        lines.append(f"  Change  : {chg:+.2f}%")
        lines.append(f"  RSI     : {min(rsis):.0f} — {max(rsis):.0f} (now {rsis[-1]:.0f})")
        lines.append(f"  Trend4H : {current_trend}")

        # Proximity to triggers
        max_buy = max(int(s["buy_conds_met"]) for s in snaps_24)
        max_sell = max(int(s["sell_conds_met"]) for s in snaps_24)
        lines.append(f"  Nearest BUY trigger  : {max_buy}/6 conds met")
        lines.append(f"  Nearest SELL trigger : {max_sell}/4 conds met")

    return "\n".join(lines)


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry", action="store_true", help="Jangan kirim TG, cetak saja")
    args = p.parse_args()

    text = build_summary()
    print(text)

    if args.dry:
        return

    settings = load_settings()
    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    if not tg._enabled:
        print("\n[warn] Telegram tidak terkonfigurasi — skip kirim.")
        return
    async with aiohttp.ClientSession() as session:
        await tg.send(session, text)
    print("\n[ok] dikirim ke Telegram.")


if __name__ == "__main__":
    asyncio.run(main())
