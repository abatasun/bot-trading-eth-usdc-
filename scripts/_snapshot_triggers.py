"""Snapshot indikator + jarak ke trigger swing policy.

Mode pakai:
    python _snapshot_triggers.py                # cetak sekali ke layar
    python _snapshot_triggers.py --watch 60     # loop refresh tiap 60s
    python _snapshot_triggers.py --csv          # append 1 baris ke logs/triggers_snapshot.csv
    python _snapshot_triggers.py --watch 300 --csv

Read-only: tidak menyentuh swing_state.json, tidak ganggu bot yang lagi jalan.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
import numpy as np

from src.config import load_settings
from src.data.ohlcv import OHLCVClient
from src.indicators.technical import (
    rsi, ema, atr, atr_spike_ratio, volume_spike_ratio,
    distance_from_ma_pct, is_bullish_rejection,
)
from src.accumulator_swing.policy import SwingPolicyConfig

CSV_PATH = Path("logs") / "triggers_snapshot.csv"
CSV_HEADER = [
    "ts_utc", "price", "rsi_1h", "ema50_1h", "dist_ema_pct",
    "atr_spike", "vol_spike", "rejection", "trend_4h",
    "buy_conds_met", "sell_conds_met", "shallow_conds_met",
    "est_buy_price", "est_sell_price", "est_shallow_price",
]


def _candles_to_arrays(candles):
    o = np.array([c.open for c in candles], dtype=float)
    h = np.array([c.high for c in candles], dtype=float)
    l = np.array([c.low for c in candles], dtype=float)
    c = np.array([c.close for c in candles], dtype=float)
    v = np.array([c.volume for c in candles], dtype=float)
    return o, h, l, c, v


async def fetch_snapshot(cfg: SwingPolicyConfig, settings) -> dict:
    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(
            session,
            settings.pool_address,
            settings.ohlcv_provider,
            settings.dexscreener_pair_url,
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

    ema_fast4 = float(ema(c4, cfg.ema_trend_fast)[-1])
    ema_slow4 = float(ema(c4, cfg.ema_trend_slow)[-1])
    if ema_fast4 > ema_slow4 and c4[-1] > ema_fast4:
        trend = "BULL"
    elif ema_fast4 < ema_slow4 and c4[-1] < ema_fast4:
        trend = "BEAR"
    else:
        trend = "NEUTRAL"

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
    shallow_conds = [
        rsi1 <= cfg.shallow_rsi_max,
        dist_pct <= cfg.shallow_dist_ema_pct,
        vol_spike >= cfg.shallow_volume_min,
    ]

    return {
        "ts_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price": price,
        "rsi1": rsi1,
        "ema_dev": ema_dev,
        "dist_pct": dist_pct,
        "atr_spike": atr_spike,
        "vol_spike": vol_spike,
        "rejection": rejection,
        "trend": trend,
        "buy_conds": buy_conds,
        "sell_conds": sell_conds,
        "shallow_conds": shallow_conds,
        "est_buy_price": ema_dev * (1 + cfg.buy_dist_ema_pct / 100),
        "est_sell_price": ema_dev * (1 + cfg.sell_dist_ema_pct / 100),
        "est_shallow_price": ema_dev * (1 + cfg.shallow_dist_ema_pct / 100),
        "cfg": cfg,
    }


def render_text(snap: dict) -> str:
    cfg: SwingPolicyConfig = snap["cfg"]
    lines = []
    lines.append("=" * 64)
    lines.append(f"SNAPSHOT  ETH/USDC   ({snap['ts_utc']})")
    lines.append("=" * 64)
    lines.append(f"Price (1H close)   : ${snap['price']:,.2f}")
    lines.append(f"RSI(14, 1H)        : {snap['rsi1']:.2f}")
    lines.append(f"EMA{cfg.ema_dev_ref}(1H)          : ${snap['ema_dev']:,.2f}")
    lines.append(f"Dist from EMA      : {snap['dist_pct']:+.2f}%")
    lines.append(f"ATR spike (1H)     : {snap['atr_spike']:.2f}x")
    lines.append(f"Volume spike (1H)  : {snap['vol_spike']:.2f}x")
    lines.append(f"Bullish rejection  : {snap['rejection']}")
    lines.append(f"Trend (4H)         : {snap['trend']}")
    lines.append("")

    def block(name, conds, labels_details):
        lines.append(f"{name}:")
        for ok, (label, detail) in zip(conds, labels_details):
            mark = "OK" if ok else " -"
            lines.append(f"  [{mark}] {label:32s} | {detail}")
        lines.append(f"  -> {sum(conds)}/{len(conds)} kondisi terpenuhi")
        lines.append("")

    block(
        "BUY (dip dalam) - butuh SEMUA",
        snap["buy_conds"],
        [
            (f"RSI <= {cfg.buy_rsi_max}",
             f"now {snap['rsi1']:.1f}, butuh -{max(0, snap['rsi1'] - cfg.buy_rsi_max):.1f} pt"),
            (f"Dist EMA <= {cfg.buy_dist_ema_pct}%",
             f"now {snap['dist_pct']:+.2f}%, butuh -{max(0, snap['dist_pct'] - cfg.buy_dist_ema_pct):.2f} pt"),
            (f"ATR spike {cfg.buy_atr_spike_min}-{cfg.buy_atr_spike_max}x",
             f"now {snap['atr_spike']:.2f}x"),
            (f"Vol recovery >= {cfg.buy_volume_recovery}x",
             f"now {snap['vol_spike']:.2f}x"),
            ("Bullish rejection candle", f"now {snap['rejection']}"),
            (f"Tidak >{cfg.buy_block_above_ema_pct}% di atas EMA",
             f"now {snap['dist_pct']:+.2f}%"),
        ],
    )
    block(
        "SELL (overbought) - butuh SEMUA",
        snap["sell_conds"],
        [
            (f"RSI >= {cfg.sell_rsi_min}",
             f"now {snap['rsi1']:.1f}, butuh +{max(0, cfg.sell_rsi_min - snap['rsi1']):.1f} pt"),
            (f"Dist EMA >= +{cfg.sell_dist_ema_pct}%",
             f"now {snap['dist_pct']:+.2f}%, butuh +{max(0, cfg.sell_dist_ema_pct - snap['dist_pct']):.2f} pt"),
            (f"Vol spike >= {cfg.sell_volume_spike}x",
             f"now {snap['vol_spike']:.2f}x"),
            (f"ATR spike < {cfg.sell_block_atr_spike}x",
             f"now {snap['atr_spike']:.2f}x"),
        ],
    )
    block(
        "SHALLOW BUY (re-entry, butuh sudah pernah SELL)",
        snap["shallow_conds"],
        [
            (f"RSI <= {cfg.shallow_rsi_max}", f"now {snap['rsi1']:.1f}"),
            (f"Dist EMA <= {cfg.shallow_dist_ema_pct}%",
             f"now {snap['dist_pct']:+.2f}%"),
            (f"Vol >= {cfg.shallow_volume_min}x",
             f"now {snap['vol_spike']:.2f}x"),
        ],
    )

    lines.append("Estimasi harga untuk trigger (EMA50 dianggap statis):")
    p = snap["price"]
    lines.append(f"  BUY     -> ETH <= ${snap['est_buy_price']:,.2f} "
                 f"({(snap['est_buy_price']/p - 1)*100:+.2f}% dari sekarang)")
    lines.append(f"  SHALLOW -> ETH <= ${snap['est_shallow_price']:,.2f} "
                 f"({(snap['est_shallow_price']/p - 1)*100:+.2f}% dari sekarang)")
    lines.append(f"  SELL    -> ETH >= ${snap['est_sell_price']:,.2f} "
                 f"({(snap['est_sell_price']/p - 1)*100:+.2f}% dari sekarang)")
    lines.append("(RSI/ATR/volume tetap perlu terpenuhi; harga saja tidak cukup.)")
    return "\n".join(lines)


def append_csv(snap: dict) -> None:
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    new_file = not CSV_PATH.exists()
    with CSV_PATH.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(CSV_HEADER)
        w.writerow([
            snap["ts_utc"],
            f"{snap['price']:.4f}",
            f"{snap['rsi1']:.4f}",
            f"{snap['ema_dev']:.4f}",
            f"{snap['dist_pct']:.4f}",
            f"{snap['atr_spike']:.4f}",
            f"{snap['vol_spike']:.4f}",
            int(snap["rejection"]),
            snap["trend"],
            sum(snap["buy_conds"]),
            sum(snap["sell_conds"]),
            sum(snap["shallow_conds"]),
            f"{snap['est_buy_price']:.4f}",
            f"{snap['est_sell_price']:.4f}",
            f"{snap['est_shallow_price']:.4f}",
        ])


async def run_once(cfg: SwingPolicyConfig, settings, write_csv: bool, clear: bool) -> None:
    snap = await fetch_snapshot(cfg, settings)
    if clear:
        os.system("cls" if os.name == "nt" else "clear")
    print(render_text(snap))
    if write_csv:
        append_csv(snap)
        print(f"\n[csv] appended -> {CSV_PATH}")


async def main():
    parser = argparse.ArgumentParser(description="Swing trigger snapshot")
    parser.add_argument("--watch", type=int, default=0,
                        help="Loop refresh tiap N detik (0 = sekali jalan)")
    parser.add_argument("--csv", action="store_true",
                        help="Append baris ke logs/triggers_snapshot.csv")
    args = parser.parse_args()

    settings = load_settings()
    cfg = SwingPolicyConfig.from_settings(settings)

    if args.watch <= 0:
        await run_once(cfg, settings, write_csv=args.csv, clear=False)
        return

    print(f"[watch] refresh tiap {args.watch}s. Ctrl+C untuk berhenti.")
    try:
        while True:
            try:
                await run_once(cfg, settings, write_csv=args.csv, clear=True)
            except Exception as e:  # noqa: BLE001
                print(f"[watch] error tick: {e}", file=sys.stderr)
            await asyncio.sleep(args.watch)
    except KeyboardInterrupt:
        print("\n[watch] berhenti.")


if __name__ == "__main__":
    asyncio.run(main())
