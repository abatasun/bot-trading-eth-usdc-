"""All-Bots Dashboard — quick status overview.

Usage:
    python scripts/dashboard.py

Shows: position, PnL, RSI, trades, and market insight from all bots.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

LOGS = project_root / "logs"

# ── State Loaders ─────────────────────────────────────────────────────────


def _load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _time_ago(iso_str: str) -> str:
    """Convert ISO timestamp to 'X min ago' string."""
    if not iso_str:
        return "never"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        diff = datetime.now(timezone.utc) - dt
        mins = int(diff.total_seconds() / 60)
        if mins < 60:
            return f"{mins}m ago"
        hours = mins // 60
        if hours < 24:
            return f"{hours}h ago"
        return f"{hours // 24}d ago"
    except Exception:
        return "?"


# ── Fetch Current Price ───────────────────────────────────────────────────


async def _get_eth_price() -> float:
    """Fetch current ETH price from Binance."""
    import aiohttp
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.binance.com/api/v3/ticker/price",
                params={"symbol": "ETHUSDC"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                data = await r.json()
                return float(data["price"])
    except Exception:
        return 0.0


# ── Main Dashboard ────────────────────────────────────────────────────────


def main():
    # Get ETH price
    price = asyncio.run(_get_eth_price())
    if price == 0:
        price = 2060.0  # fallback estimate

    print()
    print("=" * 70)
    print(f"  ALL BOTS DASHBOARD — ETH ${price:,.2f}")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print("=" * 70)

    # ── RSI Divergence ────────────────────────────────────────────────
    rsi_div = _load_json(LOGS / "rsi_divergence_state.json")
    if rsi_div:
        pos = rsi_div.get("position", "?")
        entry = rsi_div.get("last_trade_price", 0)
        eth_held = 10000 / entry if entry > 0 and pos == "eth" else 0
        value = eth_held * price if pos == "eth" else 10000
        pnl = value - 10000
        pnl_pct = pnl / 10000 * 100
        updated = _time_ago(rsi_div.get("updated_at", ""))
        status = "✅" if updated != "never" and "d" not in updated else "⚠️"
        print(f"\n  {status} RSI Divergence | pos={pos.upper()} | "
              f"entry=${entry:.2f} | value=${value:,.0f} | "
              f"PnL={pnl:+.0f} ({pnl_pct:+.2f}%) | {updated}")
    else:
        print(f"\n  ❌ RSI Divergence | no state file")

    # ── Scalp ─────────────────────────────────────────────────────────
    scalp = _load_json(LOGS / "scalp_state.json")
    if scalp:
        pp = scalp.get("paper_portfolio", {})
        eth = pp.get("eth", 0)
        usdc = pp.get("usdc", 0)
        s_eth = pp.get("start_eth", 0)
        s_usdc = pp.get("start_usdc", 0)
        value = eth * price + usdc
        start = s_eth * price + s_usdc
        pnl = value - start
        pnl_pct = pnl / start * 100 if start > 0 else 0
        rsi_val = scalp.get("policy_state", {}).get("last_rsi", 0)
        trades = sum(scalp.get("policy_state", {}).get("trade_count_by_day", {}).values())
        updated = _time_ago(scalp.get("updated_at", ""))
        status = "✅" if updated != "never" and "d" not in updated else "⚠️"
        print(f"  {status} Scalp          | ETH={eth:.4f} USDC=${usdc:.0f} | "
              f"value=${value:,.0f} | PnL={pnl:+.0f} ({pnl_pct:+.2f}%) | "
              f"RSI={rsi_val:.0f} | trades={trades} | {updated}")
    else:
        print(f"  ❌ Scalp          | no state file")

    # ── Swing ─────────────────────────────────────────────────────────
    swing = _load_json(LOGS / "swing_state.json")
    if swing:
        pp = swing.get("paper_portfolio", {})
        eth = pp.get("eth", 0)
        usdc = pp.get("usdc", 0)
        s_eth = pp.get("start_eth", 0)
        s_usdc = pp.get("start_usdc", 0)
        value = eth * price + usdc
        start = s_eth * price + s_usdc
        pnl = value - start
        pnl_pct = pnl / start * 100 if start > 0 else 0
        rsi_val = swing.get("policy_state", {}).get("last_rsi", 0)
        trades = sum(swing.get("policy_state", {}).get("trade_count_by_day", {}).values())
        updated = _time_ago(swing.get("updated_at", ""))
        status = "✅" if updated != "never" and "d" not in updated else "⚠️"
        print(f"  {status} Swing          | ETH={eth:.4f} USDC=${usdc:.0f} | "
              f"value=${value:,.0f} | PnL={pnl:+.0f} ({pnl_pct:+.2f}%) | "
              f"RSI={rsi_val:.0f} | trades={trades} | {updated}")
    else:
        print(f"  ❌ Swing          | no state file")

    # ── Mean Reversion ────────────────────────────────────────────────
    mr = _load_json(LOGS / "mean_reversion_state.json")
    if mr:
        pos = mr.get("position", "usdc")
        usdc_bal = mr.get("usdc_balance", 10000)
        eth_bal = mr.get("eth_balance", 0)
        value = eth_bal * price + usdc_bal
        pnl = value - 10000
        pnl_pct = pnl / 10000 * 100
        trades = mr.get("total_trades", 0)
        total_pnl = mr.get("total_pnl_pct", 0)
        updated = _time_ago(mr.get("updated_at", ""))
        status = "✅" if updated != "never" and "d" not in updated else "⚠️"
        print(f"  {status} Mean Reversion | pos={pos.upper()} | "
              f"value=${value:,.0f} | PnL={pnl:+.0f} ({pnl_pct:+.2f}%) | "
              f"trades={trades} | cum_pnl={total_pnl:+.2f}% | {updated}")
    else:
        print(f"  ❌ Mean Reversion | no state file")

    # ── Accumulator (DCA) ─────────────────────────────────────────────
    acc = _load_json(LOGS / "accumulator_state.json")
    if acc:
        pp = acc.get("paper_portfolio", {})
        eth = pp.get("eth", 0)
        usdc = pp.get("usdc", 0)
        s_usdc = pp.get("start_usdc", 0)
        value = eth * price + usdc
        pnl = value - s_usdc
        pnl_pct = pnl / s_usdc * 100 if s_usdc > 0 else 0
        updated = _time_ago(acc.get("updated_at", ""))
        status = "✅" if updated != "never" and "d" not in updated else "⚠️"
        print(f"  {status} Accumulator    | ETH={eth:.4f} USDC=${usdc:.0f} | "
              f"value=${value:,.0f} | PnL={pnl:+.0f} ({pnl_pct:+.2f}%) | {updated}")
    else:
        print(f"  ❌ Accumulator    | no state file")

    # ── Summary ───────────────────────────────────────────────────────
    print()
    print("-" * 70)

    # Calculate totals
    total_value = 0
    total_start = 0

    if rsi_div:
        entry = rsi_div.get("last_trade_price", 0)
        if rsi_div.get("position") == "eth" and entry > 0:
            total_value += (10000 / entry) * price
        else:
            total_value += 10000
        total_start += 10000

    if scalp:
        pp = scalp.get("paper_portfolio", {})
        total_value += pp.get("eth", 0) * price + pp.get("usdc", 0)
        total_start += pp.get("start_eth", 0) * price + pp.get("start_usdc", 0)

    if swing:
        pp = swing.get("paper_portfolio", {})
        total_value += pp.get("eth", 0) * price + pp.get("usdc", 0)
        total_start += pp.get("start_eth", 0) * price + pp.get("start_usdc", 0)

    if mr:
        total_value += mr.get("eth_balance", 0) * price + mr.get("usdc_balance", 10000)
        total_start += 10000

    if acc:
        pp = acc.get("paper_portfolio", {})
        total_value += pp.get("eth", 0) * price + pp.get("usdc", 0)
        total_start += pp.get("start_usdc", 0)

    total_pnl = total_value - total_start
    total_pnl_pct = total_pnl / total_start * 100 if total_start > 0 else 0

    print(f"  TOTAL: ${total_value:,.0f} (start: ${total_start:,.0f}) | "
          f"PnL: ${total_pnl:+,.0f} ({total_pnl_pct:+.2f}%)")
    print("=" * 70)

    # ── On-Chain Intelligence ─────────────────────────────────────────
    print()
    print("  ON-CHAIN DATA (Base)")
    print("-" * 70)
    try:
        from src.data.onchain_context import OnchainAggregator
        from src.config import load_settings
        from web3 import AsyncWeb3

        async def _fetch_onchain():
            s = load_settings()
            w3 = AsyncWeb3(AsyncWeb3.AsyncHTTPProvider(s.rpc_http_url))
            agg = OnchainAggregator(
                w3, s.pool_address,
                whale_lookback_blocks=50,
                liq_lookback_blocks=50,
            )
            return await agg.fetch(reference_price=price)

        ctx = asyncio.run(_fetch_onchain())
        if ctx.price.fetch_ok:
            dev = ctx.price.deviation_pct
            dev_icon = "⚠️" if abs(dev) > 0.5 else "✅"
            print(f"  {dev_icon} Price    | on-chain: ${ctx.price.eth_price_usd:.2f} | "
                  f"deviation: {dev:+.3f}%")
        if ctx.whale.fetch_ok:
            ws = ctx.whale.whale_sentiment
            ws_icon = "🐋" if abs(ws) >= 0.3 else "  "
            print(f"  {ws_icon} Whale    | sentiment: {ws:+.2f} | "
                  f"transfers: {ctx.whale.whale_transfers_count} | "
                  f"volume: ${ctx.whale.total_whale_volume_usd:,.0f}")
        if ctx.liquidity.fetch_ok:
            liq_icon = "⚠️" if ctx.liquidity.is_thin_liquidity else "✅"
            print(f"  {liq_icon} Liq      | score: {ctx.liquidity.liquidity_score:.2f} | "
                  f"trend: {ctx.liquidity.liquidity_trend} | "
                  f"mints/burns: {ctx.liquidity.mint_count}/{ctx.liquidity.burn_count}")
        print(f"  📊 Composite | bullish: {ctx.onchain_bullish_score:+.2f} | "
              f"exec_safe: {ctx.execution_safe}")
    except Exception as e:
        print(f"  ❌ On-chain fetch failed: {e}")

    print("=" * 70)
    print()


if __name__ == "__main__":
    main()
