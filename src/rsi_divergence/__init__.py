"""RSI Divergence Trading Bot: binary all-in/all-out ETH/USDC strategy.

Detects bullish and bearish RSI divergences on 5-minute candles (5-day
lookback window) and executes full swaps (100% of available balance) on
Uniswap V3 (Base network) for the ETH/USDC pair.

Unlike ``accumulator_swing`` (multi-indicator rebalance on 1H candles),
this module focuses purely on RSI divergence patterns on a shorter
timeframe for binary positioning: fully in ETH or fully in USDC.

Sub-modules:

- ``config``      : RsiDivSettings (pydantic-settings, RSI_DIV_ prefix).
- ``detector``    : RSIDivergenceDetector -- pure computation: RSI,
                    pivot detection, divergence signal emission.
- ``executor``    : DivergenceSwapExecutor -- wraps UniswapV3Executor
                    for full-balance swaps with gas/slippage checks.
- ``runner``      : tick() and run_loop() orchestration (5-min aligned).
- ``state_store`` : Atomic JSON persistence for position and cooldown.
- ``backtest``    : Historical simulation engine with metrics.

CLI entry point: ``src.rsi_divergence_cli``.
"""

__all__ = [
    "RsiDivSettings",
    "RSIDivergenceDetector",
    "DivergenceSignal",
    "DetectorResult",
    "PivotPoint",
    "DivergenceSwapExecutor",
    "PaperSwapExecutor",
    "SwapResult",
]

# Lazy imports -- actual modules are created in subsequent tasks.
# Using try/except to avoid ImportError until modules exist.
try:
    from src.rsi_divergence.config import RsiDivSettings
except ImportError:
    RsiDivSettings = None  # type: ignore[assignment, misc]

try:
    from src.rsi_divergence.detector import (
        DetectorResult,
        DivergenceSignal,
        PivotPoint,
        RSIDivergenceDetector,
    )
except ImportError:
    RSIDivergenceDetector = None  # type: ignore[assignment, misc]
    DivergenceSignal = None  # type: ignore[assignment, misc]
    DetectorResult = None  # type: ignore[assignment, misc]
    PivotPoint = None  # type: ignore[assignment, misc]

try:
    from src.rsi_divergence.executor import (
        DivergenceSwapExecutor,
        PaperSwapExecutor,
        SwapResult,
    )
except ImportError:
    DivergenceSwapExecutor = None  # type: ignore[assignment, misc]
    PaperSwapExecutor = None  # type: ignore[assignment, misc]
    SwapResult = None  # type: ignore[assignment, misc]
