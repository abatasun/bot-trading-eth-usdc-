"""Download 4 years of ETH/USDC 1H and 4H data from Binance.

Binance max 1000 candles per request, so we paginate using startTime.
Output: data/eth_1h.csv and data/eth_4h.csv

Usage:
    python scripts/download_historical.py
"""
import csv
import os
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, ".")

import requests

BINANCE_URL = "https://api.binance.com/api/v3/klines"
SYMBOL = "ETHUSDC"
OUTPUT_DIR = Path("data")


def fetch_klines(symbol: str, interval: str, start_ms: int, end_ms: int, limit: int = 1000):
    """Fetch klines from Binance. Returns list of raw kline arrays."""
    params = {
        "symbol": symbol,
        "interval": interval,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": limit,
    }
    resp = requests.get(BINANCE_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def download_all(symbol: str, interval: str, years: int = 4) -> list:
    """Download all klines for the given interval, paginating as needed."""
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - (years * 365 * 24 * 3600 * 1000)

    all_klines = []
    cursor = start_ms
    request_count = 0

    print(f"  Downloading {symbol} {interval} from "
          f"{datetime.fromtimestamp(start_ms/1000, tz=timezone.utc).strftime('%Y-%m-%d')} "
          f"to now...")

    while cursor < now_ms:
        try:
            batch = fetch_klines(symbol, interval, cursor, now_ms, limit=1000)
        except Exception as e:
            print(f"  Error at request {request_count}: {e}. Retrying in 5s...")
            time.sleep(5)
            continue

        if not batch:
            break

        all_klines.extend(batch)
        request_count += 1

        # Move cursor past the last candle
        last_open_time = batch[-1][0]
        cursor = last_open_time + 1  # +1ms to avoid overlap

        # Progress
        if request_count % 10 == 0:
            dt = datetime.fromtimestamp(last_open_time / 1000, tz=timezone.utc)
            print(f"    ... {len(all_klines)} candles fetched (up to {dt.strftime('%Y-%m-%d')})")

        # Rate limit: Binance allows 1200 req/min, be conservative
        time.sleep(0.25)

    print(f"  Done: {len(all_klines)} candles in {request_count} requests")
    return all_klines


def save_csv(klines: list, path: Path):
    """Save klines to CSV: ts,open,high,low,close,volume"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "open", "high", "low", "close", "volume"])
        for k in klines:
            ts = int(k[0]) // 1000  # open_time ms -> seconds
            o = float(k[1])
            h = float(k[2])
            l = float(k[3])
            c = float(k[4])
            v = float(k[5]) * float(k[4])  # base vol * close = USD vol
            w.writerow([ts, f"{o:.4f}", f"{h:.4f}", f"{l:.4f}", f"{c:.4f}", f"{v:.2f}"])
    print(f"  Saved: {path} ({len(klines)} rows)")


def main():
    print("=" * 60)
    print("  DOWNLOAD HISTORICAL DATA — ETH/USDC 4 YEARS")
    print("=" * 60)
    print()

    # 1H data
    print("[1/2] Fetching 1H candles...")
    klines_1h = download_all(SYMBOL, "1h", years=4)
    save_csv(klines_1h, OUTPUT_DIR / "eth_1h.csv")
    print()

    # 4H data
    print("[2/2] Fetching 4H candles...")
    klines_4h = download_all(SYMBOL, "4h", years=4)
    save_csv(klines_4h, OUTPUT_DIR / "eth_4h.csv")
    print()

    print("=" * 60)
    print(f"  1H: {len(klines_1h)} candles ({len(klines_1h)/24:.0f} days)")
    print(f"  4H: {len(klines_4h)} candles ({len(klines_4h)*4/24:.0f} days)")
    print()
    print("  Next: run backtest with:")
    print("  python -m src.accumulator_swing_cli backtest \\")
    print("    --data-1h data/eth_1h.csv --data-4h data/eth_4h.csv \\")
    print("    --eth 0 --usdc 6300 --limit 35000")
    print("=" * 60)


if __name__ == "__main__":
    main()
