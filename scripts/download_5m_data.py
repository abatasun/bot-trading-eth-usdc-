"""Download historical 5-minute ETH/USDC candles from Binance.

Fetches data in batches of 1000 candles (Binance max per request) and
saves to a CSV file suitable for backtesting.

Usage:
    python scripts/download_5m_data.py --days 30 --output logs/data/ethusdc_5m_30d.csv
    python scripts/download_5m_data.py --days 90 --output logs/data/ethusdc_5m_90d.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import requests

BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
SYMBOL = "ETHUSDC"
INTERVAL = "5m"
CANDLES_PER_REQUEST = 1000
MS_PER_5MIN = 5 * 60 * 1000


def fetch_batch(end_time_ms: int) -> list[list]:
    """Fetch one batch of klines ending before end_time_ms."""
    params = {
        "symbol": SYMBOL,
        "interval": INTERVAL,
        "limit": str(CANDLES_PER_REQUEST),
        "endTime": str(end_time_ms),
    }
    resp = requests.get(BINANCE_KLINES_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def download_candles(days: int) -> list[dict]:
    """Download `days` worth of 5-minute candles from Binance."""
    total_candles_needed = days * 288  # 288 five-minute candles per day
    print(f"Downloading {total_candles_needed} candles ({days} days of 5m data)...")

    all_candles: list[dict] = []
    end_time_ms = int(time.time() * 1000)  # start from now

    batches_needed = (total_candles_needed // CANDLES_PER_REQUEST) + 1

    for batch_num in range(batches_needed):
        if len(all_candles) >= total_candles_needed:
            break

        print(f"  Batch {batch_num + 1}/{batches_needed}... ", end="", flush=True)

        try:
            data = fetch_batch(end_time_ms - 1)  # -1 to avoid overlap
        except Exception as e:
            print(f"ERROR: {e}")
            time.sleep(5)
            continue

        if not data:
            print("empty response, stopping.")
            break

        # Parse klines
        for row in data:
            candle = {
                "timestamp": int(row[0]) // 1000,  # ms → seconds
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]) * float(row[4]),  # base vol × close = USD vol
            }
            # Validate
            if candle["open"] > 0 and candle["high"] >= candle["low"] and candle["close"] > 0:
                all_candles.append(candle)

        # Move end_time to before the oldest candle in this batch
        oldest_ts_ms = int(data[0][0])
        end_time_ms = oldest_ts_ms

        print(f"got {len(data)} candles (total: {len(all_candles)})")

        # Rate limit: Binance allows 1200 requests/min, be conservative
        time.sleep(0.5)

    # Sort by timestamp (oldest first)
    all_candles.sort(key=lambda c: c["timestamp"])

    # Trim to exact amount needed
    if len(all_candles) > total_candles_needed:
        all_candles = all_candles[-total_candles_needed:]

    return all_candles


def save_csv(candles: list[dict], output_path: str) -> None:
    """Save candles to CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["timestamp", "open", "high", "low", "close", "volume"]
        )
        writer.writeheader()
        writer.writerows(candles)

    print(f"\nSaved {len(candles)} candles to {path}")


def main():
    parser = argparse.ArgumentParser(description="Download 5m ETH/USDC data from Binance")
    parser.add_argument("--days", type=int, default=30, help="Number of days to download (default: 30)")
    parser.add_argument("--output", type=str, default="logs/data/ethusdc_5m.csv", help="Output CSV path")
    args = parser.parse_args()

    candles = download_candles(args.days)

    if not candles:
        print("No candles downloaded!")
        sys.exit(1)

    save_csv(candles, args.output)

    # Print summary
    from datetime import datetime, timezone
    first_ts = datetime.fromtimestamp(candles[0]["timestamp"], tz=timezone.utc)
    last_ts = datetime.fromtimestamp(candles[-1]["timestamp"], tz=timezone.utc)
    print(f"Date range: {first_ts.date()} to {last_ts.date()}")
    print(f"Total candles: {len(candles)}")
    print(f"\nTo backtest:")
    print(f"  python -m src.rsi_divergence_cli backtest --data-file {args.output}")


if __name__ == "__main__":
    main()
