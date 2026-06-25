"""Download 4 years ETHUSDT (main pair) for proper backtest."""
import csv, time, sys
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0, ".")
import requests

URL = "https://api.binance.com/api/v3/klines"
OUTPUT = Path("data")

def fetch(symbol, interval, start_ms, end_ms):
    r = requests.get(URL, params={"symbol": symbol, "interval": interval,
                                   "startTime": start_ms, "endTime": end_ms, "limit": 1000}, timeout=30)
    r.raise_for_status()
    return r.json()

def download(symbol, interval, years=4):
    now_ms = int(time.time() * 1000)
    cursor = now_ms - years * 365 * 24 * 3600 * 1000
    all_k = []
    n = 0
    while cursor < now_ms:
        batch = fetch(symbol, interval, cursor, now_ms)
        if not batch: break
        all_k.extend(batch)
        cursor = batch[-1][0] + 1
        n += 1
        if n % 10 == 0:
            dt = datetime.fromtimestamp(batch[-1][0]/1000, tz=timezone.utc)
            print(f"  {len(all_k)} candles (to {dt.strftime('%Y-%m-%d')})")
        time.sleep(0.2)
    print(f"  Total: {len(all_k)} candles")
    return all_k

def save(klines, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts","open","high","low","close","volume"])
        for k in klines:
            ts = int(k[0])//1000
            o,h,l,c,v = float(k[1]),float(k[2]),float(k[3]),float(k[4]),float(k[5])*float(k[4])
            w.writerow([ts,f"{o:.4f}",f"{h:.4f}",f"{l:.4f}",f"{c:.4f}",f"{v:.2f}"])
    print(f"  Saved: {path}")

print("Downloading ETHUSDT 1H...")
k1 = download("ETHUSDT", "1h")
save(k1, OUTPUT / "ethusdt_1h.csv")
print("\nDownloading ETHUSDT 4H...")
k4 = download("ETHUSDT", "4h")
save(k4, OUTPUT / "ethusdt_4h.csv")
print(f"\nDone! 1H={len(k1)} 4H={len(k4)}")
print("Run: python -m src.accumulator_swing_cli backtest --data-1h data/ethusdt_1h.csv --data-4h data/ethusdt_4h.csv --eth 3 --usdc 1000 --limit 35000")
