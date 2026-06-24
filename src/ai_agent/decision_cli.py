"""CLI status command for the Trading Decision Agent.

Reads output files (decision JSON, log JSONL, config) and prints
a formatted status summary to the terminal.

Usage:
    python -m src.ai_agent.decision_cli status

Requirements covered: 7.8
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# File paths (relative to project root)
_DECISION_PATH = Path("logs/ai_agent_decision.json")
_LOG_PATH = Path("logs/ai_agent_log.jsonl")
_CONFIG_PATH = Path("config/ai_agent_config.json")


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    """Read a JSON file, returning None on failure."""
    try:
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def _read_last_log_entry(path: Path) -> Optional[dict[str, Any]]:
    """Read the last line of a JSONL file, returning None on failure."""
    try:
        if not path.exists():
            return None
        # Read last non-empty line
        last_line = ""
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    last_line = stripped
        if not last_line:
            return None
        return json.loads(last_line)
    except (json.JSONDecodeError, OSError):
        return None


def _format_timestamp(ts: Optional[int]) -> str:
    """Format a UTC epoch timestamp for display."""
    if ts is None:
        return "N/A"
    try:
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except (OSError, ValueError, OverflowError):
        return "N/A"


def _format_action(action: Optional[str]) -> str:
    """Format action with color-like indicators for terminal."""
    if action is None:
        return "N/A"
    action_upper = action.upper()
    if action_upper == "BUY":
        return "🟢 BUY"
    elif action_upper == "SELL":
        return "🔴 SELL"
    else:
        return "⚪ HOLD"


def _print_status() -> None:
    """Print formatted agent status to terminal."""
    # Read data sources
    decision = _read_json(_DECISION_PATH)
    log_entry = _read_last_log_entry(_LOG_PATH)
    config = _read_json(_CONFIG_PATH)

    print("=" * 60)
    print("  🤖 Trading Decision Agent - Status")
    print("=" * 60)

    # --- Last Decision ---
    print("\n📊 Last Decision:")
    print("-" * 40)
    if decision:
        print(f"  Action:          {_format_action(decision.get('action'))}")
        confidence = decision.get("confidence")
        if confidence is not None:
            print(f"  Confidence:      {confidence:.1%}")
        else:
            print("  Confidence:      N/A")
        score = decision.get("composite_score")
        if score is not None:
            print(f"  Composite Score: {score:+.3f}")
        else:
            print("  Composite Score: N/A")
        size = decision.get("recommended_size")
        size_usd = decision.get("recommended_size_usd")
        if size is not None:
            size_str = f"{size:.1f}%"
            if size_usd is not None:
                size_str += f" (~${size_usd:.2f})"
            print(f"  Rec. Size:       {size_str}")
        else:
            print("  Rec. Size:       N/A")
        print(f"  Timestamp:       {_format_timestamp(decision.get('timestamp'))}")
        print(f"  Decision ID:     {decision.get('decision_id', 'N/A')}")
        suppressed = decision.get("suppressed_by")
        if suppressed:
            print(f"  Suppressed By:   {suppressed}")
        reasoning = decision.get("reasoning", "")
        if reasoning:
            # Truncate long reasoning for display
            if len(reasoning) > 80:
                reasoning = reasoning[:77] + "..."
            print(f"  Reasoning:       {reasoning}")
    else:
        print("  No decision file found.")

    # --- Signal Availability (from last log entry) ---
    print("\n📡 Signal Availability:")
    print("-" * 40)
    if log_entry:
        signals = log_entry.get("signals", {})
        unavailable = log_entry.get("unavailable_sources", [])
        if signals:
            for source_id, sig_data in signals.items():
                direction = sig_data.get("direction", "?")
                strength = sig_data.get("strength", 0.0)
                available = sig_data.get("available", True)
                status = "✅" if available else "❌"
                print(f"  {status} {source_id:<25} {direction:<8} (str={strength:.2f})")
        if unavailable:
            for source_id in unavailable:
                print(f"  ❌ {source_id:<25} unavailable")
        if not signals and not unavailable:
            print("  No signal data in last log entry.")

        # Score breakdown
        breakdown = log_entry.get("score_breakdown")
        if breakdown:
            print(f"\n  Score Breakdown:")
            print(f"    Raw weighted sum:  {breakdown.get('raw_weighted_sum', 0.0):+.4f}")
            print(f"    Confluence bonus:  {breakdown.get('confluence_bonus', 0.0):+.4f}")
            print(f"    Regime bias:       {breakdown.get('regime_bias', 0.0):+.4f}")
            print(f"    Conflict penalty:  {breakdown.get('conflict_penalty', 0.0):+.4f}")

        mode = log_entry.get("mode")
        if mode:
            print(f"\n  Mode: {mode.upper()}")
    else:
        print("  No log file found.")

    # --- Config Summary ---
    print("\n⚙️  Configuration:")
    print("-" * 40)
    if config:
        print(f"  Eval Interval:   {config.get('eval_interval_sec', 'N/A')}s")
        print(f"  Buy Threshold:   {config.get('buy_threshold', 'N/A')}")
        print(f"  Sell Threshold:  {config.get('sell_threshold', 'N/A')}")
        print(f"  Buy Cooldown:    {config.get('buy_cooldown_sec', 'N/A')}s")
        print(f"  Sell Cooldown:   {config.get('sell_cooldown_sec', 'N/A')}s")
        print(f"  Min Size:        {config.get('min_size_pct', 'N/A')}%")
        print(f"  Max Size:        {config.get('max_size_pct', 'N/A')}%")
        print(f"  Absolute Max:    {config.get('absolute_max_pct', 'N/A')}%")

        weights = config.get("signal_weights", {})
        if weights:
            print(f"\n  Signal Weights:")
            for source, weight in weights.items():
                print(f"    {source:<25} {weight:.2f}")
    else:
        print("  No config file found.")

    print("\n" + "=" * 60)


def main() -> None:
    """CLI entry point."""
    args = sys.argv[1:]

    if not args or args[0] == "status":
        _print_status()
    elif args[0] in ("--help", "-h"):
        print("Usage: python -m src.ai_agent.decision_cli [status]")
        print()
        print("Commands:")
        print("  status    Print current agent status (default)")
    else:
        print(f"Unknown command: {args[0]}")
        print("Usage: python -m src.ai_agent.decision_cli [status]")
        sys.exit(1)


if __name__ == "__main__":
    main()
