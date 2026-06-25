"""Fast Alert Daemon - ALERTS ONLY (no trade execution).

Pantau kondisi BUY/SELL dengan timeframe 15m (vs 1H default).

This file is MONITORING ONLY. It sends Telegram alerts but does NOT
execute any trades. The strategy was backtested separately and showed
inconsistent walkforward performance (-0.10% to -0.14% per window), so
trading execution has been intentionally removed.

If you want to run a trading bot, use a separate runner (not this file).
This daemon is purely for monitoring and alerting via Telegram/popup.

Mirip dengan _alerts.py tapi dengan timeframe lebih kecil:

Mirip dengan _alerts.py tapi dengan timeframe lebih kecil:
- 15m candles (200 = ~50 jam data) untuk primary check
- RSI, EMA, ATR, volume spike dihitung dari 15m
- Polling default 30 detik (vs 60s default _alerts.py)
- Same alert types: NEAR_BUY, NEAR_SELL, EXTREME_OVERSOLD/OVERBOUGHT, TRIGGER_FIRED

Lebih cepat detect kondisi imminent, cocok untuk scalping / early warning.
Trade-off: lebih banyak noise, mungkin ada false signal.

Usage:
    python alerts_fast.py                   # default 30s polling, 15m
    python alerts_fast.py --interval 15    # 15s polling (more responsive)
    python alerts_fast.py --tf 5m          # pakai 5m (lebih agresif)
    python alerts_fast.py --no-popup       # nonaktifkan popup
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiohttp
import numpy as np

from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.indicators.technical import (
    rsi, ema, atr, atr_spike_ratio, volume_spike_ratio,
    distance_from_ma_pct, is_bullish_rejection,
)
from src.accumulator_swing.policy import SwingPolicyConfig
from src.infra.telegram import TelegramNotifier

# ── Konfigurasi alert (15m-tuned) ────────────────────────────────
NEAR_BUY_THRESHOLD = 4      # dari 6 kondisi
WARMING_BUY_THRESHOLD = 3
NEAR_SELL_THRESHOLD = 3     # dari 4 kondisi
WARMING_SELL_THRESHOLD = 2
EXTREME_OVERSOLD_RSI = 25.0  # 15m: RSI < 25 = oversold (vs 20 untuk 1H)
EXTREME_OVERBOUGHT_RSI = 75.0  # 15m: RSI > 75 = overbought
RATE_LIMIT_MINUTES_STRONG = 15  # lebih sering dari 1H alert (30 min)
RATE_LIMIT_MINUTES_WARM = 60    # lebih sering dari 1H alert (120 min)

SWING_LOG = Path("logs") / "swing_paper.csv"


def _candles_to_arrays(candles):
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


@dataclass
class AlertState:
    last_sent: dict = field(default_factory=dict)
    last_swing_log_size: int = 0
    last_swing_log_lines: int = 0


def _can_send(state: AlertState, key: str, rate_limit_minutes: int) -> bool:
    now = time.time()
    last = state.last_sent.get(key, 0)
    if now - last < rate_limit_minutes * 60:
        return False
    state.last_sent[key] = now
    return True


def windows_toast(title: str, body: str) -> None:
    """Popup Windows (winotify → fallback ctypes)."""
    try:
        from winotify import Notification, audio  # type: ignore
        n = Notification(app_id="Fast Alerts", title=title, msg=body, duration="short")
        n.set_audio(audio.Default, loop=False)
        n.show()
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, body, title, 0x40)
    except Exception as e:
        print(f"[popup] gagal: {e}", file=sys.stderr)


async def fetch_snapshot(cfg: SwingPolicyConfig, settings, tf: str = "15m") -> dict:
    """Fetch candles dari timeframe pilihan."""
    limit = 200 if tf == "15m" else (288 if tf == "5m" else 96)
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session, settings.pool_address,
            settings.ohlcv_provider, settings.dexscreener_pair_url,
        )
        c_fast = await client.get(tf, limit=limit)

    o, h, l, c, v = _candles_to_arrays(c_fast)

    price = float(c[-1])
    rsi1 = float(rsi(c, cfg.rsi_period)[-1])
    ema_dev = float(ema(c, cfg.ema_dev_ref)[-1])
    dist_pct = float(distance_from_ma_pct(c, ema(c, cfg.ema_dev_ref))[-1])
    atr_arr = atr(h, l, c, cfg.atr_period)
    atr_spike = float(atr_spike_ratio(atr_arr, period=20)[-1])
    vol_spike = float(volume_spike_ratio(v, period=20)[-1])
    rejection = bool(is_bullish_rejection(o, h, l, c)[-1])

    buy_conds = [
        rsi1 <= cfg.buy_rsi_max,
        dist_pct <= cfg.buy_dist_ema_pct,
        cfg.buy_atr_spike_min <= atr_spike <= cfg.buy_atr_spike_max,
        vol_spike >= cfg.buy_volume_recovery,
        rejection,
        dist_pct < cfg.buy_block_above_ema_pct,
    ]
    sell_conds = [
        rsi1 >= cfg.sell_rsi_min,
        dist_pct >= cfg.sell_dist_ema_pct,
        vol_spike >= cfg.sell_volume_spike,
        atr_spike < cfg.sell_block_atr_spike,
    ]
    return {
        "tf": tf, "price": price, "rsi": rsi1, "dist": dist_pct,
        "atr_spike": atr_spike, "vol_spike": vol_spike,
        "rejection": rejection,
        "buy_met": sum(buy_conds), "buy_total": len(buy_conds),
        "sell_met": sum(sell_conds), "sell_total": len(sell_conds),
    }


def check_swing_log_changes(state: AlertState) -> Optional[str]:
    if not SWING_LOG.exists():
        return None
    size = SWING_LOG.stat().st_size
    if state.last_swing_log_size == 0:
        state.last_swing_log_size = size
        try:
            state.last_swing_log_lines = sum(1 for _ in SWING_LOG.open("r", encoding="utf-8"))
        except Exception:
            state.last_swing_log_lines = 0
        return None
    if size <= state.last_swing_log_size:
        return None
    try:
        with SWING_LOG.open("r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return None
    if len(lines) <= state.last_swing_log_lines:
        state.last_swing_log_size = size
        return None
    new_lines = lines[state.last_swing_log_lines:]
    state.last_swing_log_lines = len(lines)
    state.last_swing_log_size = size
    return "\n".join(line.rstrip() for line in new_lines)


async def send_alert(
    session: aiohttp.ClientSession,
    tg: TelegramNotifier,
    use_telegram: bool,
    use_popup: bool,
    title: str,
    body: str,
) -> None:
    print(f"[FAST-ALERT] {title}\n{body}\n", flush=True)
    if use_telegram and tg._enabled:
        try:
            await tg.info(session, f"[FAST] {title}\n{body}")
        except Exception as e:
            print(f"[telegram] gagal: {e}", file=sys.stderr)
    if use_popup:
        try:
            windows_toast(title, body)
        except Exception as e:
            print(f"[popup] gagal: {e}", file=sys.stderr)


async def loop(args):
    settings = load_settings()
    cfg = SwingPolicyConfig.from_settings(settings)
    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    state = AlertState()
    tf = args.tf

    print(f"[alerts-fast] mulai. tf={tf} | interval={args.interval}s | telegram={'on' if (args.telegram and tg._enabled) else 'off'} | popup={'on' if args.popup else 'off'}", flush=True)
    print(f"[alerts-fast] Thresholds (15m-tuned):")
    print(f"  - NEAR_BUY        : >= {NEAR_BUY_THRESHOLD}/6 kondisi BUY (rate-limit {RATE_LIMIT_MINUTES_STRONG}m)")
    print(f"  - WARMING_BUY     : >= {WARMING_BUY_THRESHOLD}/6 kondisi BUY (rate-limit {RATE_LIMIT_MINUTES_WARM}m)")
    print(f"  - EXTREME_OVERSOLD: RSI <= {EXTREME_OVERSOLD_RSI} (rate-limit {RATE_LIMIT_MINUTES_STRONG}m)")
    print(f"  - NEAR_SELL       : >= {NEAR_SELL_THRESHOLD}/4 kondisi SELL (rate-limit {RATE_LIMIT_MINUTES_STRONG}m)")
    print(f"  - WARMING_SELL    : >= {WARMING_SELL_THRESHOLD}/4 kondisi SELL (rate-limit {RATE_LIMIT_MINUTES_WARM}m)")
    print(f"  - EXTREME_OVERBOUGHT: RSI >= {EXTREME_OVERBOUGHT_RSI} (rate-limit {RATE_LIMIT_MINUTES_STRONG}m)")
    print(f"  - TRIGGER_FIRED   : baris baru di {SWING_LOG} (rate-limit {RATE_LIMIT_MINUTES_STRONG}m)")
    print(flush=True)

    async with aiohttp.ClientSession() as session:
        while True:
            try:
                trade_diff = check_swing_log_changes(state)
                if trade_diff and _can_send(state, "TRIGGER_FIRED", RATE_LIMIT_MINUTES_STRONG):
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🚀 TRIGGER_FIRED — Swing bot eksekusi!",
                        trade_diff,
                    )

                snap = await fetch_snapshot(cfg, settings, tf=tf)
                ts = datetime.now(timezone.utc).strftime("%H:%M:%S")

                summary = (
                    f"[{ts}] tf={snap['tf']} px=${snap['price']:.2f} RSI={snap['rsi']:.1f} "
                    f"dist={snap['dist']:+.2f}% atr={snap['atr_spike']:.2f}x "
                    f"vol={snap['vol_spike']:.2f}x rej={snap['rejection']} "
                    f"BUY={snap['buy_met']}/{snap['buy_total']} "
                    f"SELL={snap['sell_met']}/{snap['sell_total']}"
                )
                print(summary, flush=True)

                # NEAR_BUY
                if snap["buy_met"] >= NEAR_BUY_THRESHOLD and _can_send(state, "NEAR_BUY", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"[{snap['tf']}] BUY: {snap['buy_met']}/{snap['buy_total']} kondisi\n"
                        f"px=${snap['price']:.2f} RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}% ATR spike={snap['atr_spike']:.2f}x\n"
                        f"vol spike={snap['vol_spike']:.2f}x rejection={snap['rejection']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"⚠️ NEAR_BUY ({snap['tf']})",
                        body,
                    )
                elif snap["buy_met"] >= WARMING_BUY_THRESHOLD and _can_send(state, "WARMING_BUY", RATE_LIMIT_MINUTES_WARM):
                    body = (
                        f"[{snap['tf']}] BUY: {snap['buy_met']}/{snap['buy_total']} (berkembang)\n"
                        f"px=${snap['price']:.2f} RSI={snap['rsi']:.2f}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"🟡 WARMING_BUY ({snap['tf']})",
                        body,
                    )

                # EXTREME_OVERSOLD
                if snap["rsi"] <= EXTREME_OVERSOLD_RSI and _can_send(state, "EXTREME_OVERSOLD", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"[{snap['tf']}] RSI={snap['rsi']:.2f} (≤ {EXTREME_OVERSOLD_RSI})\n"
                        f"px=${snap['price']:.2f} BUY conds={snap['buy_met']}/{snap['buy_total']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"🔥 EXTREME_OVERSOLD ({snap['tf']})",
                        body,
                    )

                # NEAR_SELL
                if snap["sell_met"] >= NEAR_SELL_THRESHOLD and _can_send(state, "NEAR_SELL", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"[{snap['tf']}] SELL: {snap['sell_met']}/{snap['sell_total']} kondisi\n"
                        f"px=${snap['price']:.2f} RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}% vol spike={snap['vol_spike']:.2f}x"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"⚠️ NEAR_SELL ({snap['tf']})",
                        body,
                    )
                elif snap["sell_met"] >= WARMING_SELL_THRESHOLD and _can_send(state, "WARMING_SELL", RATE_LIMIT_MINUTES_WARM):
                    body = (
                        f"[{snap['tf']}] SELL: {snap['sell_met']}/{snap['sell_total']} (berkembang)\n"
                        f"px=${snap['price']:.2f} RSI={snap['rsi']:.2f}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"🟡 WARMING_SELL ({snap['tf']})",
                        body,
                    )

                # EXTREME_OVERBOUGHT
                if snap["rsi"] >= EXTREME_OVERBOUGHT_RSI and _can_send(state, "EXTREME_OVERBOUGHT", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"[{snap['tf']}] RSI={snap['rsi']:.2f} (≥ {EXTREME_OVERBOUGHT_RSI})\n"
                        f"px=${snap['price']:.2f} SELL conds={snap['sell_met']}/{snap['sell_total']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        f"🔥 EXTREME_OVERBOUGHT ({snap['tf']})",
                        body,
                    )
            except Exception as e:
                print(f"[alerts-fast] error tick: {e}", file=sys.stderr, flush=True)

            await asyncio.sleep(args.interval)


def main():
    p = argparse.ArgumentParser(description="Fast alert daemon (15m/5m)")
    p.add_argument("--interval", type=int, default=30, help="Detik antar polling (default 30)")
    p.add_argument("--tf", choices=["5m", "15m", "30m"], default="15m", help="Timeframe")
    p.add_argument("--no-telegram", dest="telegram", action="store_false", default=True)
    p.add_argument("--no-popup", dest="popup", action="store_false", default=True)
    args = p.parse_args()
    try:
        asyncio.run(loop(args))
    except KeyboardInterrupt:
        print("\n[alerts-fast] berhenti.")


if __name__ == "__main__":
    main()
