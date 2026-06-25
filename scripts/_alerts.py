"""Alert daemon: pantau snapshot indikator & log trade swing, kirim notifikasi
ketika kondisi mendekati / mencapai trigger.

Channel notifikasi:
- Telegram (jika TELEGRAM_BOT_TOKEN/CHAT_ID di .env)
- Windows toast (winotify) atau MessageBox (ctypes) sebagai fallback

Aturan alert (default):
- NEAR_BUY        : BUY conds >= 4/6
- EXTREME_OVERSOLD: RSI <= 20
- NEAR_SELL       : SELL conds >= 3/4
- TRIGGER_FIRED   : ada baris baru di logs/swing_paper.csv

Rate-limit: 1 alert per kondisi per 30 menit.
Pakai:
    python _alerts.py                  # poll tiap 60 detik
    python _alerts.py --interval 30    # custom interval
    python _alerts.py --no-popup       # nonaktifkan popup Windows
    python _alerts.py --no-telegram    # nonaktifkan Telegram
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

# ── Konfigurasi alert ───────────────────────────────────────────────
NEAR_BUY_THRESHOLD = 4    # dari 6 kondisi (alert kuat: hampir eksekusi)
WARMING_BUY_THRESHOLD = 3 # dari 6 kondisi (alert ringan: kondisi berkembang)
NEAR_SELL_THRESHOLD = 3   # dari 4 kondisi (alert kuat)
WARMING_SELL_THRESHOLD = 2  # dari 4 kondisi (alert ringan)
EXTREME_OVERSOLD_RSI = 20.0
EXTREME_OVERBOUGHT_RSI = 80.0
RATE_LIMIT_MINUTES_STRONG = 30   # NEAR_*, EXTREME_*, TRIGGER_FIRED
RATE_LIMIT_MINUTES_WARM = 120    # WARMING_* (lebih jarang, biar tidak spam)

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
    last_sent: dict = field(default_factory=dict)  # key -> epoch ts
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
    """Best-effort popup di Windows. Pakai winotify kalau ada, kalau tidak
    fallback ke MessageBox via ctypes."""
    try:
        from winotify import Notification, audio  # type: ignore
        n = Notification(app_id="Swing Alerts", title=title, msg=body, duration="short")
        n.set_audio(audio.Default, loop=False)
        n.show()
        return
    except Exception:
        pass
    try:
        import ctypes
        # MB_ICONINFORMATION = 0x40, MB_OK = 0
        ctypes.windll.user32.MessageBoxW(0, body, title, 0x40)
    except Exception as e:
        print(f"[popup] gagal: {e}", file=sys.stderr)


async def fetch_snapshot(cfg: SwingPolicyConfig, settings) -> dict:
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session, settings.pool_address,
            settings.ohlcv_provider, settings.dexscreener_pair_url,
        )
        c1h = await client.get("1h", limit=200)
        c4h = await client.get("4h", limit=220)

    o1, h1, l1, c1, v1 = _candles_to_arrays(c1h)
    o4, h4, l4, c4, v4 = _candles_to_arrays(c4h)

    price = float(c1[-1])
    rsi1 = float(rsi(c1, cfg.rsi_period)[-1])
    ema_dev = float(ema(c1, cfg.ema_dev_ref)[-1])
    dist_pct = float(distance_from_ma_pct(c1, ema(c1, cfg.ema_dev_ref))[-1])
    atr_arr = atr(h1, l1, c1, cfg.atr_period)
    atr_spike = float(atr_spike_ratio(atr_arr, period=20)[-1])
    vol_spike = float(volume_spike_ratio(v1, period=20)[-1])
    rejection = bool(is_bullish_rejection(o1, h1, l1, c1)[-1])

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
        "price": price, "rsi": rsi1, "dist": dist_pct,
        "atr_spike": atr_spike, "vol_spike": vol_spike,
        "rejection": rejection,
        "buy_met": sum(buy_conds), "buy_total": len(buy_conds),
        "sell_met": sum(sell_conds), "sell_total": len(sell_conds),
    }


def check_swing_log_changes(state: AlertState) -> Optional[str]:
    """Deteksi baris baru di logs/swing_paper.csv (= bot beneran trade)."""
    if not SWING_LOG.exists():
        return None
    size = SWING_LOG.stat().st_size
    if state.last_swing_log_size == 0:
        # First run: baseline
        state.last_swing_log_size = size
        try:
            state.last_swing_log_lines = sum(1 for _ in SWING_LOG.open("r", encoding="utf-8"))
        except Exception:
            state.last_swing_log_lines = 0
        return None
    if size <= state.last_swing_log_size:
        return None
    # Baca baris terakhir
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
    print(f"[ALERT] {title}\n{body}\n", flush=True)
    if use_telegram and tg._enabled:
        try:
            await tg.info(session, f"{title}\n{body}")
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

    print(f"[alerts] mulai. interval={args.interval}s | telegram={'on' if (args.telegram and tg._enabled) else 'off'} | popup={'on' if args.popup else 'off'}", flush=True)
    print(f"[alerts] Rules:")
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
                # Cek log trade swing dulu (paling penting)
                trade_diff = check_swing_log_changes(state)
                if trade_diff and _can_send(state, "TRIGGER_FIRED", RATE_LIMIT_MINUTES_STRONG):
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🚀 TRIGGER_FIRED — Swing bot eksekusi!",
                        trade_diff,
                    )

                snap = await fetch_snapshot(cfg, settings)
                ts = datetime.now(timezone.utc).strftime("%H:%M:%S")

                summary = (
                    f"px=${snap['price']:.2f} RSI={snap['rsi']:.1f} "
                    f"dist={snap['dist']:+.2f}% atr={snap['atr_spike']:.2f}x "
                    f"vol={snap['vol_spike']:.2f}x rej={snap['rejection']} "
                    f"BUY={snap['buy_met']}/{snap['buy_total']} "
                    f"SELL={snap['sell_met']}/{snap['sell_total']}"
                )
                print(f"[{ts}] {summary}", flush=True)

                # NEAR_BUY (kuat)
                if snap["buy_met"] >= NEAR_BUY_THRESHOLD and _can_send(state, "NEAR_BUY", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"BUY conditions: {snap['buy_met']}/{snap['buy_total']}\n"
                        f"px=${snap['price']:.2f}  RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}%  ATR spike={snap['atr_spike']:.2f}x\n"
                        f"vol spike={snap['vol_spike']:.2f}x  rejection={snap['rejection']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "⚠️ NEAR_BUY — Swing bot dekat eksekusi BUY",
                        body,
                    )
                # WARMING_BUY (ringan) — hanya fire kalau di bawah NEAR_BUY threshold
                elif snap["buy_met"] >= WARMING_BUY_THRESHOLD and _can_send(state, "WARMING_BUY", RATE_LIMIT_MINUTES_WARM):
                    body = (
                        f"BUY conditions: {snap['buy_met']}/{snap['buy_total']} (kondisi mulai berkembang)\n"
                        f"px=${snap['price']:.2f}  RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}%  ATR spike={snap['atr_spike']:.2f}x\n"
                        f"vol spike={snap['vol_spike']:.2f}x  rejection={snap['rejection']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🟡 WARMING_BUY — kondisi BUY berkembang",
                        body,
                    )

                # EXTREME_OVERSOLD
                if snap["rsi"] <= EXTREME_OVERSOLD_RSI and _can_send(state, "EXTREME_OVERSOLD", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"RSI={snap['rsi']:.2f} (≤ {EXTREME_OVERSOLD_RSI})\n"
                        f"px=${snap['price']:.2f}  dist EMA={snap['dist']:+.2f}%\n"
                        f"BUY conds={snap['buy_met']}/{snap['buy_total']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🔥 EXTREME_OVERSOLD — capitulation territory",
                        body,
                    )

                # NEAR_SELL (kuat)
                if snap["sell_met"] >= NEAR_SELL_THRESHOLD and _can_send(state, "NEAR_SELL", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"SELL conditions: {snap['sell_met']}/{snap['sell_total']}\n"
                        f"px=${snap['price']:.2f}  RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}%  vol spike={snap['vol_spike']:.2f}x"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "⚠️ NEAR_SELL — Swing bot dekat eksekusi SELL",
                        body,
                    )
                # WARMING_SELL (ringan)
                elif snap["sell_met"] >= WARMING_SELL_THRESHOLD and _can_send(state, "WARMING_SELL", RATE_LIMIT_MINUTES_WARM):
                    body = (
                        f"SELL conditions: {snap['sell_met']}/{snap['sell_total']} (kondisi mulai berkembang)\n"
                        f"px=${snap['price']:.2f}  RSI={snap['rsi']:.2f}\n"
                        f"dist EMA={snap['dist']:+.2f}%  vol spike={snap['vol_spike']:.2f}x"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🟡 WARMING_SELL — kondisi SELL berkembang",
                        body,
                    )

                # EXTREME_OVERBOUGHT
                if snap["rsi"] >= EXTREME_OVERBOUGHT_RSI and _can_send(state, "EXTREME_OVERBOUGHT", RATE_LIMIT_MINUTES_STRONG):
                    body = (
                        f"RSI={snap['rsi']:.2f} (≥ {EXTREME_OVERBOUGHT_RSI})\n"
                        f"px=${snap['price']:.2f}  dist EMA={snap['dist']:+.2f}%\n"
                        f"SELL conds={snap['sell_met']}/{snap['sell_total']}"
                    )
                    await send_alert(
                        session, tg, args.telegram, args.popup,
                        "🔥 EXTREME_OVERBOUGHT — euphoric territory",
                        body,
                    )
            except Exception as e:
                print(f"[alerts] error tick: {e}", file=sys.stderr, flush=True)

            await asyncio.sleep(args.interval)


def main():
    p = argparse.ArgumentParser(description="Swing alert daemon")
    p.add_argument("--interval", type=int, default=60, help="Detik antar polling (default 60)")
    p.add_argument("--no-telegram", dest="telegram", action="store_false", default=True)
    p.add_argument("--no-popup", dest="popup", action="store_false", default=True)
    args = p.parse_args()
    try:
        asyncio.run(loop(args))
    except KeyboardInterrupt:
        print("\n[alerts] berhenti.")


if __name__ == "__main__":
    main()
