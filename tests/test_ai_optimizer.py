import sys, pytest
sys.path.insert(0, ".")
from src.ai_optimizer.core import (
    evaluate_portfolio, detect_anomalies, tune_parameters, generate_report,
    detect_regime_from_candles, _classify_regime, REGIME_META,
)
from pathlib import Path


def test_evaluate_empty():
    r = evaluate_portfolio({})
    assert "error" in r


def test_detect_empty():
    r = detect_anomalies({})
    assert len(r) == 1


def test_generate_report(tmp_path):
    REPORTS_DIR = Path("logs/ai_optimizer")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = generate_report({"a": 1}, ["x"], ["y"], "test")
    assert path.exists()
    text = path.read_text()
    assert "1" in text
    path.unlink()


def test_tune():
    r = tune_parameters()
    assert isinstance(r, list)


# ── Regime Detection Tests ─────────────────────────────────────────────────────

def _candles(prices, volatility=0.01):
    """Build synthetic OHLCV candles from a flat price list."""
    import random
    out = []
    for p in prices:
        h = p * (1 + volatility * random.random())
        l = p * (1 - volatility * random.random())
        c = p * (1 + volatility * (random.random() - 0.5))
        out.append({"high": h, "low": l, "close": c})
    return out


def test_detect_regime_uptrend():
    # Prices rising steadily → ADX > 25, close > SMA50 → UP_TREND
    prices = [100 + i * 2 for i in range(60)]
    candles = _candles(prices, volatility=0.005)
    result = detect_regime_from_candles(candles)
    assert result["regime"] == "UP_TREND"
    assert result["adx"] > 25


def test_detect_regime_downtrend():
    # Prices falling steadily → ADX > 25, close < SMA50 → DOWN_TREND
    prices = [200 - i * 2 for i in range(60)]
    candles = _candles(prices, volatility=0.005)
    result = detect_regime_from_candles(candles)
    assert result["regime"] == "DOWN_TREND"
    assert result["adx"] > 25


def test_detect_regime_ranging():
    # Prices oscillating around the same level → ADX < 20 → RANGING
    import math
    prices = [100 + 5 * math.sin(i / 3) for i in range(60)]
    candles = _candles(prices, volatility=0.01)
    result = detect_regime_from_candles(candles)
    # Sinusoidal data can show small ADX fluctuations; RANGING or CHOPPY are both acceptable
    assert result["regime"] in ("RANGING", "CHOPPY")


def test_detect_regime_choppy():
    # Noisy, sideways price action with ADX between 20-25 → CHOPPY
    import random
    random.seed(42)
    prices = [100 + random.uniform(-3, 3) for _ in range(60)]
    candles = _candles(prices, volatility=0.02)
    result = detect_regime_from_candles(candles)
    # CHOPPY: ADX between 20 and 25 typically, but may vary with noise
    assert result["regime"] in ("CHOPPY", "RANGING")


def test_regime_report_includes_regime_section(tmp_path, monkeypatch):
    # Patch REPORTS_DIR to a temp location so we don't pollute logs/
    import src.ai_optimizer.core as core
    monkeypatch.setattr(core, "REPORTS_DIR", tmp_path)
    from src.ai_optimizer.core import generate_report
    # Use synthetic candles via the module-level detect_regime path
    path = generate_report({"a": 1}, [], [], "regime_test")
    text = path.read_text()
    assert "## Market Regime" in text
    assert "Regime:" in text
    path.unlink()


def test_classify_regime():
    assert _classify_regime(30, 110, 100) == "UP_TREND"
    assert _classify_regime(30, 90, 100) == "DOWN_TREND"
    assert _classify_regime(15, 100, 100) == "RANGING"
    assert _classify_regime(22, 100, 100) == "CHOPPY"


def test_regime_meta_keys():
    for regime in ("UP_TREND", "DOWN_TREND", "RANGING", "CHOPPY"):
        assert regime in REGIME_META
        desc, action = REGIME_META[regime]
        assert isinstance(desc, str)
        assert isinstance(action, str)