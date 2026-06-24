from __future__ import annotations
import json, math, os, asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, List
import numpy as np

REPORTS_DIR = Path("logs/ai_optimizer")
STATE_FILE = Path("logs/asset_rotation_state.json")

INITIAL_CASH = 6000.0


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except (json.JSONDecodeError, IOError):
        return {}


def evaluate_portfolio(state: dict | None = None) -> dict[str, Any]:
    if state is None:
        state = load_state()
    if not state:
        return {"error": "No state"}
    cash = state.get("cash_usd", 0.0)
    holdings = state.get("holdings", {})
    peak = state.get("equity_peak_usd", 0.0)

    # equity = cash + sum(qty * price); price is not in state, so equity = cash
    equity = cash
    if holdings:
        # holdings exist but prices unavailable — note it
        equity = cash  # holdings value unknown without price feed

    equity = float(equity)
    peak = float(peak)
    cash = float(cash)

    total_return_pct = ((equity - INITIAL_CASH) / INITIAL_CASH * 100) if INITIAL_CASH > 0 else 0.0
    drawdown_pct = ((peak - equity) / peak * 100) if peak > 0 else 0.0
    num_holdings = len(holdings)

    metrics = {
        "equity": round(equity, 2),
        "cash": round(cash, 2),
        "holdings": holdings,
        "num_holdings": num_holdings,
        "total_return_pct": round(total_return_pct, 2),
        "drawdown_pct": round(drawdown_pct, 2),
        "peak": round(peak, 2),
    }
    return metrics


def detect_anomalies(state: dict | None = None) -> list[str]:
    if state is None:
        state = load_state()
    anomalies = []
    if not state:
        anomalies.append("No portfolio state found")
        return anomalies

    # Rule 5: corrupt state (error key present)
    if "error" in state:
        anomalies.append(f"Corrupt state file: error key present — {state.get('error')}")

    cash = float(state.get("cash_usd", 0.0))
    holdings = state.get("holdings", {})
    peak = float(state.get("equity_peak_usd", 0.0))
    equity = cash  # holdings priced without price feed

    # Rule 1: single-asset concentration risk — only 1 holding and cash very low
    if len(holdings) == 1 and cash < INITIAL_CASH * 0.10:
        anomalies.append("Single-asset concentration risk: only 1 holding + low cash")

    # Rule 2: drawdown > 5% from peak
    if peak > 0:
        dd = (peak - equity) / peak * 100
        if dd > 5:
            anomalies.append(f"Drawdown {dd:.1f}% exceeds 5% threshold")

    # Rule 3: stale state — no evaluation for > 7 days
    last_ts = state.get("last_eval_timestamp")
    if last_ts:
        try:
            now_ts = int(datetime.utcnow().timestamp())
            days_since = (now_ts - int(last_ts)) / 86400
            if days_since > 7:
                anomalies.append(f"Stale state: {days_since:.0f} days since last eval")
        except (ValueError, TypeError):
            pass

    # Rule 4: cash < 10% of initial
    if cash < INITIAL_CASH * 0.10:
        anomalies.append(f"Low cash: ${cash:.0f} (< 10% of ${INITIAL_CASH:.0f})")

    return anomalies


def generate_report(eval_metrics: dict, anomalies: list[str], recommendations: list[str], title: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
    path = REPORTS_DIR / f"{title}_{datetime.utcnow().strftime('%Y-%m-%d')}.md"
    lines = [f"# {title} — {ts}\n", "## Metrics\n"]
    for k, v in eval_metrics.items():
        lines.append(f"- {k}: {v}\n")
    lines.append("## Anomalies\n")
    if not anomalies:
        lines.append("- No anomalies detected\n")
    for a in anomalies:
        lines.append(f"- {a}\n")
    lines.append("## Recommendations\n")
    for r in recommendations:
        lines.append(f"- {r}\n")
    lines.append("*Disclaimer: AI Optimizer is advisory only. No trades executed.*")
    path.write_text("".join(lines))
    return path


def tune_parameters() -> list[str]:
    try:
        from src.asset_rotation.config import ARConfig
        from src.asset_rotation.state_store import load_state
    except ImportError as e:
        return [f"Import error: {e} — run asset_rotation bot first"]

    current = ARConfig()
    raw_state = load_state()
    # load_state returns PortfolioState; convert to dict
    if hasattr(raw_state, "to_dict"):
        state = raw_state.to_dict()
    elif isinstance(raw_state, dict):
        state = raw_state
    else:
        state = {}

    recommendations = []

    if not state or (isinstance(state, dict) and not state.get("cash_usd")):
        recommendations.append("No state available — run asset_rotation bot first")
        return recommendations

    cash = state.get("cash_usd", 0.0)
    holdings = state.get("holdings", {})
    num_held = len(holdings)

    regime = "NORMAL"
    if num_held >= 3 and cash < 1000:
        regime = "HIGH_CONCENTRATION"
        recommendations.append(
            f"Regime: {regime} — Consider reducing tranche_pct from {current.tranche_pct} to 0.20"
        )
    elif num_held == 0 and cash >= 5000:
        regime = "HIGH_CASH_IDLE"
        recommendations.append(
            f"Regime: {regime} — Lower rotation_threshold from {current.rotation_threshold} to 0.55 to capture more signals"
        )
    elif num_held >= 2 and cash > 2000:
        regime = "BALANCED"
        recommendations.append(
            f"Regime: {regime} — Parameters look balanced. Consider tightening rotation_threshold to 0.65 for higher quality entries"
        )
    else:
        regime = "NORMAL"
        recommendations.append(f"Regime: {regime} — No changes recommended")

    recommendations.append(
        f"Current: rotation_threshold={current.rotation_threshold}, "
        f"exit_threshold={current.exit_threshold}, tranche_pct={current.tranche_pct}"
    )
    recommendations.append("REKOMENDASI — tidak otomatis applied")
    return recommendations


# ── Regime Detection ──────────────────────────────────────────────────────────

def _sma(prices: np.ndarray, period: int) -> np.ndarray:
    """Simple moving average."""
    sma = np.full_like(prices, np.nan)
    for i in range(period - 1, len(prices)):
        sma[i] = np.mean(prices[i - period + 1 : i + 1])
    return sma


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Average True Range."""
    tr = np.maximum(high - low, np.maximum(np.abs(high - np.roll(close, 1)), np.abs(low - np.roll(close, 1))))
    tr[0] = high[0] - low[0]
    atr = np.full_like(tr, np.nan)
    atr[period - 1] = np.mean(tr[:period])
    for i in range(period, len(tr)):
        atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period
    return atr


def _adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Average Directional Index (ADX), +DI14, -DI14."""
    n = len(high)
    tr = np.maximum(high - low, np.maximum(np.abs(high - np.roll(close, 1)), np.abs(low - np.roll(close, 1))))
    tr[0] = high[0] - low[0]

    plus_dm = np.where(
        (high - np.roll(high, 1)) > (np.roll(low, 1) - low),
        np.maximum(high - np.roll(high, 1), 0),
        0.0,
    )
    plus_dm[0] = 0.0

    minus_dm = np.where(
        (np.roll(low, 1) - low) > (high - np.roll(high, 1)),
        np.maximum(np.roll(low, 1) - low, 0),
        0.0,
    )
    minus_dm[0] = 0.0

    # Smooth with Wilder's method
    atr_smooth = np.full(n, np.nan)
    atr_smooth[period - 1] = np.sum(tr[:period])
    for i in range(period, n):
        atr_smooth[i] = atr_smooth[i - 1] - atr_smooth[i - 1] / period + tr[i]

    plus_dm_smooth = np.full(n, np.nan)
    plus_dm_smooth[period - 1] = np.sum(plus_dm[:period])
    for i in range(period, n):
        plus_dm_smooth[i] = plus_dm_smooth[i - 1] - plus_dm_smooth[i - 1] / period + plus_dm[i]

    minus_dm_smooth = np.full(n, np.nan)
    minus_dm_smooth[period - 1] = np.sum(minus_dm[:period])
    for i in range(period, n):
        minus_dm_smooth[i] = minus_dm_smooth[i - 1] - minus_dm_smooth[i - 1] / period + minus_dm[i]

    plus_di = np.where(atr_smooth != 0, (plus_dm_smooth / atr_smooth) * 100, 0.0)
    minus_di = np.where(atr_smooth != 0, (minus_dm_smooth / atr_smooth) * 100, 0.0)

    di_sum = plus_di + minus_di
    dx = np.where(di_sum != 0, np.abs(plus_di - minus_di) / di_sum * 100, 0.0)

    adx = np.full(n, np.nan)
    adx[period * 2 - 1] = np.mean(dx[period : period * 2])
    for i in range(period * 2, n):
        adx[i] = (adx[i - 1] * (period - 1) + dx[i]) / period

    return adx


def _classify_regime(adx: float, close: float, sma50: float) -> str:
    if adx > 25 and close > sma50:
        return "UP_TREND"
    if adx > 25 and close < sma50:
        return "DOWN_TREND"
    if adx < 20:
        return "RANGING"
    return "CHOPPY"


REGIME_META = {
    "UP_TREND": ("Market is trending up.", "Activate Breakout Hunter, reduce mean-reversion bots."),
    "DOWN_TREND": ("Market is trending down.", "Activate Inverse ML, reduce risk."),
    "RANGING": ("Market is consolidating.", "All bots active, range trading optimal."),
    "CHOPPY": ("Market is noisy.", "Reduce position sizes, wait for clarity."),
}


def detect_regime_from_candles(candles: List) -> dict:
    """Compute regime from a list of candle dicts with 'high', 'low', 'close'."""
    n = len(candles)
    if n < 50:
        return {"regime": "CHOPPY", "adx": 0.0, "sma50": 0.0, "close": 0.0,
               "description": "Insufficient data for regime detection.",
               "recommended_action": "Wait for more data."}

    highs  = np.array([c["high"]  for c in candles], dtype=float)
    lows   = np.array([c["low"]   for c in candles], dtype=float)
    closes = np.array([c["close"] for c in candles], dtype=float)

    sma50  = _sma(closes, 50)
    adx14  = _adx(highs, lows, closes, 14)

    # Use last valid values
    valid_idx = np.where(~np.isnan(adx14))[0]
    if valid_idx.size == 0:
        return {"regime": "CHOPPY", "adx": 0.0, "sma50": 0.0, "close": float(closes[-1]),
               "description": "Insufficient data for regime detection.",
               "recommended_action": "Wait for more data."}

    idx = valid_idx[-1]
    adx_val = float(adx14[idx])
    sma_val = float(sma50[idx])
    close_val = float(closes[-1])

    regime = _classify_regime(adx_val, close_val, sma_val)
    desc, action = REGIME_META[regime]

    return {
        "regime": regime,
        "adx": round(adx_val, 2),
        "sma50": round(sma_val, 2),
        "close": round(close_val, 2),
        "description": desc,
        "recommended_action": action,
    }


async def _fetch_ethusdt_4h() -> List:
    """Fetch ETHUSDT 4H candles via src.ml_scalper_cli.fetch_binance."""
    try:
        from src.ml_scalper_cli import fetch_binance
        return await fetch_binance(days=7, interval="4h")
    except ImportError:
        return []


def detect_regime() -> dict:
    """Main entry point: fetch candles then compute regime."""
    try:
        candles = asyncio.run(_fetch_ethusdt_4h())
    except Exception:
        candles = []
    return detect_regime_from_candles(candles)


# ── Report with Regime ─────────────────────────────────────────────────────────

def generate_report(eval_metrics: dict, anomalies: list[str], recommendations: list[str], title: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
    path = REPORTS_DIR / f"{title}_{datetime.utcnow().strftime('%Y-%m-%d')}.md"

    # Detect regime for the report
    regime_data = detect_regime()

    lines = [f"# {title} — {ts}\n"]
    lines.append("## Market Regime\n")
    lines.append(f"- Regime: {regime_data['regime']}\n")
    lines.append(f"- ADX14: {regime_data['adx']}\n")
    lines.append(f"- SMA50: {regime_data['sma50']}\n")
    lines.append(f"- Close: {regime_data['close']}\n")
    lines.append(f"- Description: {regime_data['description']}\n")
    lines.append(f"- Recommended Action: {regime_data['recommended_action']}\n")
    lines.append("\n## Metrics\n")
    for k, v in eval_metrics.items():
        lines.append(f"- {k}: {v}\n")
    lines.append("## Anomalies\n")
    if not anomalies:
        lines.append("- No anomalies detected\n")
    for a in anomalies:
        lines.append(f"- {a}\n")
    lines.append("## Recommendations\n")
    for r in recommendations:
        lines.append(f"- {r}\n")
    lines.append("*Disclaimer: AI Optimizer is advisory only. No trades executed.*")
    path.write_text("".join(lines))
    return path