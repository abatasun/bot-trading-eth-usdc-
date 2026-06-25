"""Quick script to check bot statuses from the dashboard API."""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def check_dashboard_bots():
    """Check bots via dashboard API."""
    try:
        r = urllib.request.urlopen("http://localhost:8000/api/bots")
        data = json.loads(r.read())
        print(f"{'Bot Name':<25} {'Status':<10} {'Mode':<6} {'Uptime':<10} {'Error'}")
        print("-" * 70)
        for b in data:
            uptime = f"{b['uptime_seconds']}s" if b['uptime_seconds'] > 0 else "-"
            error = b.get('error_reason') or ""
            print(f"{b['name']:<25} {b['status']:<10} {b['mode']:<6} {uptime:<10} {error}")
    except Exception as e:
        print(f"  Dashboard API unavailable: {e}")


def check_top_detector():
    """Check top detector status via state files."""
    print()
    print("=" * 70)
    print("  TOP DETECTOR STATUS")
    print("=" * 70)

    state_dir = Path("logs")
    assets = ["ETH", "BTC", "SOL", "XRP", "DOGE", "XLM", "AVAX", "NEAR", "SUI", "LTC", "TRX"]

    now = time.time()
    stale_threshold = 5 * 3600  # 5 hours (slightly more than 4H interval)

    any_evaluated = False
    stale_count = 0

    for symbol in assets:
        state_file = state_dir / f"top_detector_state_{symbol.lower()}.json"
        if not state_file.exists():
            continue

        try:
            with state_file.open("r") as f:
                data = json.load(f)
            last_eval = data.get("last_eval_timestamp")
            if last_eval:
                any_evaluated = True
                age = now - last_eval
                if age > stale_threshold:
                    stale_count += 1
        except (json.JSONDecodeError, OSError):
            pass

    if not any_evaluated:
        print("  Status: NOT RUNNING (no evaluations found)")
        return

    if stale_count > 0:
        print(f"  Status: STALE ({stale_count} assets not updated in >5h)")
    else:
        print("  Status: RUNNING OK")

    # Show summary from most recent state
    latest_file = max(
        (state_dir / f"top_detector_state_{s.lower()}.json" for s in assets
         if (state_dir / f"top_detector_state_{s.lower()}.json").exists()),
        key=lambda p: p.stat().st_mtime,
    )
    with latest_file.open("r") as f:
        latest = json.load(f)

    last_ts = latest.get("last_eval_timestamp")
    if last_ts:
        last_dt = datetime.fromtimestamp(last_ts, tz=timezone.utc)
        age_min = (now - last_ts) / 60
        print(f"  Last eval: {last_dt.strftime('%Y-%m-%d %H:%M UTC')} ({age_min:.0f} min ago)")

    # Count alerts
    alert_count = 0
    for symbol in assets:
        state_file = state_dir / f"top_detector_state_{symbol.lower()}.json"
        if state_file.exists():
            try:
                with state_file.open("r") as f:
                    d = json.load(f)
                if d.get("is_alert_active"):
                    alert_count += 1
            except (json.JSONDecodeError, OSError):
                pass

    print(f"  Active alerts: {alert_count}/11 assets")


if __name__ == "__main__":
    print("=" * 70)
    print("  BOT STATUS CHECK")
    print("=" * 70)
    print()
    check_dashboard_bots()
    check_top_detector()
    print()
