"""Simple continuous loop for paper trading (since CLI `run` is not implemented)."""
import subprocess, sys, time, os
from pathlib import Path

os.chdir(Path(__file__).parent)
i = 0
while True:
    ts = time.strftime("%H:%M:%S")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "src.ml_scalper_cli", "tick", "paper"],
            capture_output=True, text=True, timeout=120,
        )
        out = r.stdout + r.stderr
        action = "unknown"
        for line in out.splitlines():
            if "Action:" in line:
                action = line.split("Action:")[-1].strip()
                break
        print(f"[{ts}] Tick {i}: action={action}")
        sys.stdout.flush()
        i += 1
    except Exception as e:
        print(f"[{ts}] Tick error: {e}")
        sys.stdout.flush()
    time.sleep(300)
