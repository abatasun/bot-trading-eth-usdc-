"""AI Agent: Regime Detector + Adaptive Parameter Tuning + Trading Decision Agent.

Modul ini menambahkan "kecerdasan" ke bot dengan:

1. **Regime Detector** — classify market jadi 4 state:
   - TRENDING_UP: harga naik konsisten
   - TRENDING_DOWN: harga turun konsisten
   - VOLATILE: harga bergerak liar (banyak peluang swing)
   - SIDEWAYS: harga datar (sedikit peluang)

2. **Adaptive Tuner** — adjust parameter bot berdasarkan regime:
   - Di VOLATILE: turunkan threshold (lebih agresif, banyak peluang)
   - Di SIDEWAYS: naikkan threshold (lebih sabar, hindari false signal)
   - Di TRENDING_UP: block sell (jangan jual di uptrend)
   - Di TRENDING_DOWN: block buy (jangan beli di downtrend)

3. **Trading Decision Agent** — koordinasi semua sinyal menjadi keputusan trading:
   - Aggregate sinyal dari 6 sumber (Regime, Bottom Multi/Macro, RSI, ML, Price Action)
   - Hitung composite score (-1.0 to +1.0)
   - Generate keputusan buy/sell/hold dengan confidence scoring
   - Intelligent position sizing berdasarkan regime dan exposure
   - Performance tracking dan adaptive weight adjustment

Cara kerja (sederhana, tanpa ML library berat):
- Pakai fitur statistik dari data harga (volatility, trend slope, ADX)
- Classify dengan rule sederhana (decision tree manual)
- Tidak butuh training data atau GPU — murni hitung statistik

Kenapa bukan ML berat:
- Data crypto terlalu noisy untuk model kompleks
- Overfitting adalah risiko utama
- Rule-based regime detector sudah cukup efektif
- Bisa di-debug dan di-explain (tidak black-box)
"""

# ─── Existing exports ─────────────────────────────────────────────────────────
from src.ai_agent.regime_detector import RegimeDetector, MarketRegime
from src.ai_agent.adaptive_tuner import AdaptiveTuner, AdaptiveConfig
from src.ai_agent.market_data import MarketSnapshot, fetch_market_snapshot

# ─── Data Models ──────────────────────────────────────────────────────────────
from src.ai_agent.models import (
    SignalDirection,
    TradeAction,
    NormalizedSignal,
    SignalBundle,
    ScoreResult,
    SizeResult,
    DecisionOutput,
    PortfolioSnapshot,
    TradeOutcome,
    AgentState,
    PerformanceSummary,
    AgentConfig,
)

# ─── Signal Adapters ─────────────────────────────────────────────────────────
from src.ai_agent.signal_adapters import (
    SignalAdapter,
    RegimeDetectorAdapter,
    BottomDetectorMultiAdapter,
    BottomDetectorMacroAdapter,
    RSIDivergenceAdapter,
    MLClassifierAdapter,
    PriceActionAdapter,
)

# ─── Core Components ─────────────────────────────────────────────────────────
from src.ai_agent.config_manager import ConfigManager
from src.ai_agent.signal_aggregator import SignalAggregator
from src.ai_agent.composite_scorer import CompositeScorer
from src.ai_agent.decision_generator import DecisionGenerator
from src.ai_agent.position_sizer import PositionSizer
from src.ai_agent.trade_journal import TradeJournal

# ─── Main Orchestrator ────────────────────────────────────────────────────────
from src.ai_agent.decision_agent import TradingDecisionAgent

__all__ = [
    # Existing
    "RegimeDetector",
    "MarketRegime",
    "AdaptiveTuner",
    "AdaptiveConfig",
    "MarketSnapshot",
    "fetch_market_snapshot",
    # Data Models
    "SignalDirection",
    "TradeAction",
    "NormalizedSignal",
    "SignalBundle",
    "ScoreResult",
    "SizeResult",
    "DecisionOutput",
    "PortfolioSnapshot",
    "TradeOutcome",
    "AgentState",
    "PerformanceSummary",
    "AgentConfig",
    # Signal Adapters
    "SignalAdapter",
    "RegimeDetectorAdapter",
    "BottomDetectorMultiAdapter",
    "BottomDetectorMacroAdapter",
    "RSIDivergenceAdapter",
    "MLClassifierAdapter",
    "PriceActionAdapter",
    # Core Components
    "ConfigManager",
    "SignalAggregator",
    "CompositeScorer",
    "DecisionGenerator",
    "PositionSizer",
    "TradeJournal",
    # Main Orchestrator
    "TradingDecisionAgent",
]
