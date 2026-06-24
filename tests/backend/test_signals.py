"""Tests for the Signal Service."""

import json
import os
import tempfile
from pathlib import Path

import pytest

from src.dashboard.backend.models.signal import BottomSignal, Signal, SignalType
from src.dashboard.backend.services.signal_service import SignalService


@pytest.fixture
def tmp_logs(tmp_path):
    """Create a temporary logs directory with test data."""
    return tmp_path


@pytest.fixture
def accumulator_csv(tmp_logs):
    """Create a sample accumulator_paper.csv."""
    content = (
        "ts_utc,mode,reason,price,usd_in,eth_out,fee_usd,eth_balance,usdc_balance\n"
        "2026-05-14T18:19:17+00:00,paper,weekly_dca,2312.8357,200.0000,0.08617233,0.8976,0.08617233,6099.8000\n"
        "2026-05-17T00:25:41+00:00,paper,weekly_dca,2182.7403,200.0000,0.09130836,0.8976,0.09130836,2945.8000\n"
    )
    csv_path = tmp_logs / "accumulator_paper.csv"
    csv_path.write_text(content, encoding="utf-8")
    return csv_path


@pytest.fixture
def swing_csv(tmp_logs):
    """Create a sample swing_paper.csv with buy/sell actions."""
    content = (
        "ts_utc,mode,action,reason,price,eth_delta,usdc_delta,fee_usd,eth_balance,usdc_balance,equity_usd,tx_hash\n"
        "2026-05-18T03:00:00+00:00,paper,BUY,reaccum_tranche_1,2119.3600,+0.28211692,-600.0000,2.2927,0.78211692,1399.8000,3057.3873,\n"
        "2026-05-23T20:46:37+00:00,paper,SELL,scalp_sell_1,2126.0000,-0.14497940,+306.9474,1.2788,0.82154992,1330.4594,3077.0745,\n"
    )
    csv_path = tmp_logs / "swing_paper.csv"
    csv_path.write_text(content, encoding="utf-8")
    return csv_path


@pytest.fixture
def trades_history_csv(tmp_logs):
    """Create a sample trades_history.csv (CsvTradeLogger format)."""
    content = (
        "ts_utc,action,position_id,side,price,size_eth,pnl_usd,reason,extra\n"
        "2026-05-20T11:00:00+00:00,open,pos1,buy,2127.82,0.234,0.0,drawdown_buy,\n"
        "2026-05-21T15:00:00+00:00,close,pos1,sell,2200.00,0.234,16.89,take_profit,\n"
    )
    csv_path = tmp_logs / "trades_history.csv"
    csv_path.write_text(content, encoding="utf-8")
    return csv_path


@pytest.fixture
def bottom_detector_state(tmp_logs):
    """Create sample bottom_detector_state_eth.json."""
    data = {
        "version": 1,
        "last_eval_timestamp": 1779782400,
        "confluence_score": 0.75,
        "signal_active": {
            "volume": True,
            "mtf_rsi": False,
            "funding_rate": True,
            "exchange_flow": False,
        },
        "is_buy_active": True,
        "updated_at": "2026-05-26T08:00:01+00:00",
    }
    path = tmp_logs / "bottom_detector_state_eth.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def macro_bottom_state(tmp_logs):
    """Create sample macro_bottom_state_eth.json."""
    data = {
        "version": 1,
        "last_eval_ts": 1779773374,
        "score": 0.24,
        "signal_available": {
            "ma200_distance": True,
            "weekly_rsi": True,
            "volatility_compression": True,
        },
        "signal_strengths": {
            "ma200_distance": 0.43,
            "weekly_rsi": 0.0,
            "volatility_compression": 0.88,
        },
        "last_alert_ts": None,
        "is_macro_bottom": False,
        "updated_at": "2026-05-26T05:29:34+00:00",
    }
    path = tmp_logs / "macro_bottom_state_eth.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TestSignalServiceGetSignals:
    """Tests for SignalService.get_signals()."""

    def test_returns_empty_when_no_files(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert signals == []

    def test_parses_accumulator_csv_as_buy_signals(self, tmp_logs, accumulator_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert len(signals) == 2
        assert all(s.type == SignalType.BUY for s in signals)
        assert signals[0].bot_source == "accumulator"
        assert signals[0].price == 2182.7403  # Most recent first
        assert signals[1].price == 2312.8357

    def test_parses_swing_csv_buy_and_sell(self, tmp_logs, swing_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert len(signals) == 2
        # Sorted descending by timestamp
        assert signals[0].type == SignalType.SELL
        assert signals[0].price == 2126.0
        assert signals[1].type == SignalType.BUY
        assert signals[1].price == 2119.36

    def test_parses_trades_history_csv(self, tmp_logs, trades_history_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert len(signals) == 2
        # Sorted descending
        assert signals[0].type == SignalType.SELL
        assert signals[0].price == 2200.0
        assert signals[1].type == SignalType.BUY
        assert signals[1].price == 2127.82

    def test_sorted_descending_by_timestamp(
        self, tmp_logs, accumulator_csv, swing_csv
    ):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        timestamps = [s.timestamp for s in signals]
        assert timestamps == sorted(timestamps, reverse=True)

    def test_from_filter_inclusive(self, tmp_logs, accumulator_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        # 2026-05-17T00:25:41+00:00 = 1778977541
        from_ts = 1778977541
        signals = service.get_signals(from_ts=from_ts)
        assert len(signals) == 1
        assert signals[0].price == 2182.7403

    def test_to_filter_inclusive(self, tmp_logs, accumulator_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        # 2026-05-14T18:19:17+00:00 = 1778782757
        to_ts = 1778782757
        signals = service.get_signals(to_ts=to_ts)
        assert len(signals) == 1
        assert signals[0].price == 2312.8357

    def test_from_and_to_filter(self, tmp_logs, swing_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        # Only get the BUY on 2026-05-18T03:00:00+00:00 = 1779073200
        from_ts = 1779073200
        to_ts = 1779073200
        signals = service.get_signals(from_ts=from_ts, to_ts=to_ts)
        assert len(signals) == 1
        assert signals[0].type == SignalType.BUY

    def test_max_500_signals(self, tmp_logs):
        """Ensure at most 500 signals are returned."""
        # Create a CSV with 600 rows
        lines = ["ts_utc,mode,action,reason,price,eth_delta,usdc_delta,fee_usd,eth_balance,usdc_balance,equity_usd,tx_hash\n"]
        for i in range(600):
            ts = f"2026-05-{(i % 28) + 1:02d}T{(i % 24):02d}:00:00+00:00"
            lines.append(
                f"{ts},paper,BUY,reason_{i},{2000 + i},+0.1,-200,1.0,1.0,1000,3000,\n"
            )
        csv_path = tmp_logs / "bulk_paper.csv"
        csv_path.write_text("".join(lines), encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert len(signals) == 500

    def test_reason_truncated_to_200_chars(self, tmp_logs):
        """Ensure reason is truncated to 200 characters."""
        long_reason = "x" * 300
        content = (
            "ts_utc,mode,action,reason,price,eth_delta,usdc_delta,fee_usd,eth_balance,usdc_balance,equity_usd,tx_hash\n"
            f"2026-05-18T03:00:00+00:00,paper,BUY,{long_reason},2119.36,+0.28,-600,2.29,0.78,1399.8,3057.39,\n"
        )
        csv_path = tmp_logs / "long_reason_paper.csv"
        csv_path.write_text(content, encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert len(signals) == 1
        assert len(signals[0].reason) <= 200

    def test_handles_invalid_csv_gracefully(self, tmp_logs):
        """Invalid CSV files should be skipped without error."""
        csv_path = tmp_logs / "broken_paper.csv"
        csv_path.write_text("not,a,valid\ncsv,file,content\n", encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert signals == []

    def test_bot_source_derived_from_filename(self, tmp_logs, swing_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        assert all(s.bot_source == "swing" for s in signals)

    def test_iso_timestamp_format(self, tmp_logs, accumulator_csv):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_signals()
        for s in signals:
            assert s.timestamp.endswith("Z")
            assert "T" in s.timestamp


class TestSignalServiceGetBottomSignals:
    """Tests for SignalService.get_bottom_signals()."""

    def test_returns_empty_when_no_files(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert signals == []

    def test_parses_bottom_detector_state(self, tmp_logs, bottom_detector_state):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert len(signals) == 1
        s = signals[0]
        assert s.asset == "eth"
        assert s.confluence_score == 0.75
        assert s.alert_fired is True
        assert len(s.signals_detail) == 4

    def test_parses_macro_bottom_state(self, tmp_logs, macro_bottom_state):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert len(signals) == 1
        s = signals[0]
        assert s.asset == "eth"
        assert s.confluence_score == 0.24
        assert s.alert_fired is False
        assert len(s.signals_detail) == 3
        # Check signal_strengths are included
        strengths = {d["signal"]: d["strength"] for d in s.signals_detail}
        assert strengths["ma200_distance"] == 0.43

    def test_combines_both_detector_types(
        self, tmp_logs, bottom_detector_state, macro_bottom_state
    ):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert len(signals) == 2

    def test_sorted_descending_by_timestamp(
        self, tmp_logs, bottom_detector_state, macro_bottom_state
    ):
        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        timestamps = [s.timestamp for s in signals]
        assert timestamps == sorted(timestamps, reverse=True)

    def test_handles_invalid_json_gracefully(self, tmp_logs):
        """Invalid JSON files should be skipped."""
        path = tmp_logs / "bottom_detector_state_btc.json"
        path.write_text("not valid json{{{", encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert signals == []

    def test_handles_missing_updated_at(self, tmp_logs):
        """Files without updated_at should be skipped."""
        data = {"confluence_score": 0.5, "signal_active": {}, "is_buy_active": False}
        path = tmp_logs / "bottom_detector_state_sol.json"
        path.write_text(json.dumps(data), encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert signals == []

    def test_skips_generic_bottom_detector_state(self, tmp_logs):
        """The generic bottom_detector_state.json (without asset) should be skipped."""
        data = {
            "confluence_score": 0.5,
            "signal_active": {"volume": True},
            "is_buy_active": True,
            "updated_at": "2026-05-26T08:00:01+00:00",
        }
        path = tmp_logs / "bottom_detector_state.json"
        path.write_text(json.dumps(data), encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert signals == []

    def test_multiple_assets(self, tmp_logs):
        """Multiple asset files should all be parsed."""
        for asset in ["btc", "sol", "avax"]:
            data = {
                "confluence_score": 0.5,
                "signal_active": {"volume": True},
                "is_buy_active": False,
                "updated_at": f"2026-05-26T0{asset.__len__()}:00:00+00:00",
            }
            path = tmp_logs / f"bottom_detector_state_{asset}.json"
            path.write_text(json.dumps(data), encoding="utf-8")

        service = SignalService(logs_dir=str(tmp_logs))
        signals = service.get_bottom_signals()
        assert len(signals) == 3
        assets = {s.asset for s in signals}
        assert assets == {"btc", "sol", "avax"}


class TestSignalServiceBotSourceDerivation:
    """Tests for bot_source derivation from filenames."""

    def test_accumulator_paper(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        path = Path("accumulator_paper.csv")
        assert service._derive_bot_source(path) == "accumulator"

    def test_rsi_divergence_trades(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        path = Path("rsi_divergence_trades.csv")
        assert service._derive_bot_source(path) == "rsi_divergence"

    def test_swing_paper(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        path = Path("swing_paper.csv")
        assert service._derive_bot_source(path) == "swing"

    def test_trades_history(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        path = Path("trades_history.csv")
        assert service._derive_bot_source(path) == "trades_history"

    def test_scalp_paper(self, tmp_logs):
        service = SignalService(logs_dir=str(tmp_logs))
        path = Path("scalp_paper.csv")
        assert service._derive_bot_source(path) == "scalp"
