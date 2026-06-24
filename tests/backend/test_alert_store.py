"""Tests for the AlertStore service."""

import json
from pathlib import Path

import pytest

from src.dashboard.backend.models.alert import Alert, AlertSeverity, AlertType
from src.dashboard.backend.services.alert_store import AlertStore


@pytest.fixture
def tmp_logs(tmp_path: Path) -> Path:
    """Create a temporary logs directory."""
    return tmp_path


@pytest.fixture
def store(tmp_logs: Path) -> AlertStore:
    """Create an AlertStore pointing at the temp logs dir."""
    return AlertStore(logs_dir=tmp_logs)


class TestAlertStoreEmpty:
    """Tests when no alert files exist."""

    def test_returns_empty_list_when_no_files(self, store: AlertStore):
        result = store.get_alerts()
        assert result == []

    def test_returns_empty_list_when_dir_missing(self, tmp_path: Path):
        store = AlertStore(logs_dir=tmp_path / "nonexistent")
        result = store.get_alerts()
        assert result == []


class TestBottomDetectorAlerts:
    """Tests for bottom_detector_state_*.json parsing."""

    def test_active_buy_generates_alert(self, tmp_logs: Path, store: AlertStore):
        state = {
            "version": 1,
            "last_eval_timestamp": 1779782400,
            "confluence_score": 0.75,
            "signal_active": {"volume": True, "mtf_rsi": True},
            "is_buy_active": True,
            "last_buy_recommendation_ts": None,
            "last_notification_ts": 1779782400,
            "updated_at": "2026-05-26T08:00:01+00:00",
        }
        (tmp_logs / "bottom_detector_state_eth.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert.type == AlertType.BOTTOM_DETECTED
        assert alert.asset == "ETH"
        assert alert.severity == AlertSeverity.CRITICAL
        assert "0.75" in alert.message

    def test_inactive_buy_no_notification_no_alert(
        self, tmp_logs: Path, store: AlertStore
    ):
        state = {
            "version": 1,
            "confluence_score": 0.0,
            "is_buy_active": False,
            "last_notification_ts": None,
            "updated_at": "2026-05-26T08:00:01+00:00",
        }
        (tmp_logs / "bottom_detector_state_btc.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 0

    def test_low_confluence_gets_warning_severity(
        self, tmp_logs: Path, store: AlertStore
    ):
        state = {
            "version": 1,
            "confluence_score": 0.3,
            "is_buy_active": True,
            "last_notification_ts": None,
            "updated_at": "2026-05-26T08:00:01+00:00",
        }
        (tmp_logs / "bottom_detector_state_sol.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        assert alerts[0].severity == AlertSeverity.WARNING
        assert alerts[0].asset == "SOL"

    def test_invalid_json_skipped(self, tmp_logs: Path, store: AlertStore):
        (tmp_logs / "bottom_detector_state_eth.json").write_text(
            "not valid json", encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert alerts == []


class TestMacroBottomAlerts:
    """Tests for macro_bottom_state_*.json parsing."""

    def test_macro_bottom_detected(self, tmp_logs: Path, store: AlertStore):
        state = {
            "version": 1,
            "score": 0.85,
            "is_macro_bottom": True,
            "last_alert_ts": 1779773374,
            "updated_at": "2026-05-26T05:29:34+00:00",
        }
        (tmp_logs / "macro_bottom_state_eth.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert.type == AlertType.MACRO_BOTTOM
        assert alert.asset == "ETH"
        assert alert.severity == AlertSeverity.CRITICAL
        assert "0.85" in alert.message

    def test_no_macro_bottom_no_alert_ts(self, tmp_logs: Path, store: AlertStore):
        state = {
            "version": 1,
            "score": 0.24,
            "is_macro_bottom": False,
            "last_alert_ts": None,
            "updated_at": "2026-05-26T05:29:34+00:00",
        }
        (tmp_logs / "macro_bottom_state_btc.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 0

    def test_past_alert_ts_generates_warning(self, tmp_logs: Path, store: AlertStore):
        state = {
            "version": 1,
            "score": 0.5,
            "is_macro_bottom": False,
            "last_alert_ts": 1779700000,
            "updated_at": "2026-05-25T01:00:00+00:00",
        }
        (tmp_logs / "macro_bottom_state_sol.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        assert alerts[0].severity == AlertSeverity.WARNING
        assert alerts[0].asset == "SOL"


class TestRsiDivergenceAlerts:
    """Tests for RSI divergence CSV parsing."""

    def test_trades_csv_parsed(self, tmp_logs: Path, store: AlertStore):
        csv_content = (
            "timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
            "fee_usd,eth_balance,usdc_balance\n"
            "2026-05-23T14:00:05+00:00,paper,BUY,bullish_divergence,"
            "2060.48,4.853,10000.0,0.0,0.0,0.0\n"
        )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            csv_content, encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert.type == AlertType.RSI_DIVERGENCE
        assert alert.asset == "ETH"
        assert "BUY" in alert.message
        assert "2060.48" in alert.message

    def test_paper_csv_parsed(self, tmp_logs: Path, store: AlertStore):
        csv_content = (
            "timestamp,signal_type,direction,amount_in,amount_out,price,"
            "fee,eth_balance,usdc_balance\n"
            "2026-05-23T14:00:05+00:00,bullish,BUY,10000.0,4.853,"
            "2060.48,0.0,0.0,0.0\n"
        )
        (tmp_logs / "rsi_divergence_paper.csv").write_text(
            csv_content, encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 1
        alert = alerts[0]
        assert alert.type == AlertType.RSI_DIVERGENCE
        assert "bullish" in alert.message

    def test_empty_csv_returns_empty(self, tmp_logs: Path, store: AlertStore):
        csv_content = (
            "timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
            "fee_usd,eth_balance,usdc_balance\n"
        )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            csv_content, encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert alerts == []


class TestFiltering:
    """Tests for type filtering."""

    def test_filter_by_type(self, tmp_logs: Path, store: AlertStore):
        # Create bottom detector alert
        (tmp_logs / "bottom_detector_state_eth.json").write_text(
            json.dumps({
                "confluence_score": 0.8,
                "is_buy_active": True,
                "last_notification_ts": 1779782400,
                "updated_at": "2026-05-26T08:00:01+00:00",
            }),
            encoding="utf-8",
        )
        # Create macro bottom alert
        (tmp_logs / "macro_bottom_state_eth.json").write_text(
            json.dumps({
                "score": 0.9,
                "is_macro_bottom": True,
                "last_alert_ts": 1779773374,
                "updated_at": "2026-05-26T05:29:34+00:00",
            }),
            encoding="utf-8",
        )

        # Filter for bottom_detected only
        alerts = store.get_alerts(alert_type="bottom_detected")
        assert len(alerts) == 1
        assert alerts[0].type == AlertType.BOTTOM_DETECTED

        # Filter for macro_bottom only
        alerts = store.get_alerts(alert_type="macro_bottom")
        assert len(alerts) == 1
        assert alerts[0].type == AlertType.MACRO_BOTTOM

    def test_invalid_type_filter_returns_empty(self, store: AlertStore):
        alerts = store.get_alerts(alert_type="nonexistent_type")
        assert alerts == []


class TestLimitAndSorting:
    """Tests for limit clamping and timestamp sorting."""

    def test_default_limit_is_50(self, tmp_logs: Path, store: AlertStore):
        # Create many alerts via RSI divergence CSV
        rows = ["timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
                "fee_usd,eth_balance,usdc_balance"]
        for i in range(60):
            rows.append(
                f"2026-05-{10 + i // 24:02d}T{i % 24:02d}:00:00+00:00,"
                f"paper,BUY,bullish_divergence,2000.0,1.0,2000.0,0.0,1.0,0.0"
            )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            "\n".join(rows), encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 50

    def test_limit_capped_at_200(self, tmp_logs: Path, store: AlertStore):
        rows = ["timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
                "fee_usd,eth_balance,usdc_balance"]
        for i in range(250):
            day = 1 + i // 24
            hour = i % 24
            rows.append(
                f"2026-05-{day:02d}T{hour:02d}:00:00+00:00,"
                f"paper,BUY,bullish_divergence,2000.0,1.0,2000.0,0.0,1.0,0.0"
            )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            "\n".join(rows), encoding="utf-8"
        )

        alerts = store.get_alerts(limit=999)
        assert len(alerts) == 200

    def test_sorted_by_timestamp_descending(self, tmp_logs: Path, store: AlertStore):
        csv_content = (
            "timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
            "fee_usd,eth_balance,usdc_balance\n"
            "2026-05-20T10:00:00+00:00,paper,BUY,bullish_divergence,"
            "2000.0,1.0,2000.0,0.0,1.0,0.0\n"
            "2026-05-22T10:00:00+00:00,paper,BUY,bullish_divergence,"
            "2100.0,1.0,2100.0,0.0,1.0,0.0\n"
            "2026-05-21T10:00:00+00:00,paper,BUY,bullish_divergence,"
            "2050.0,1.0,2050.0,0.0,1.0,0.0\n"
        )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            csv_content, encoding="utf-8"
        )

        alerts = store.get_alerts()
        assert len(alerts) == 3
        # Should be sorted descending
        assert alerts[0].timestamp > alerts[1].timestamp
        assert alerts[1].timestamp > alerts[2].timestamp

    def test_limit_of_1_returns_single(self, tmp_logs: Path, store: AlertStore):
        csv_content = (
            "timestamp,mode,action,reason,price,eth_amount,usdc_amount,"
            "fee_usd,eth_balance,usdc_balance\n"
            "2026-05-20T10:00:00+00:00,paper,BUY,bullish_divergence,"
            "2000.0,1.0,2000.0,0.0,1.0,0.0\n"
            "2026-05-22T10:00:00+00:00,paper,BUY,bullish_divergence,"
            "2100.0,1.0,2100.0,0.0,1.0,0.0\n"
        )
        (tmp_logs / "rsi_divergence_trades.csv").write_text(
            csv_content, encoding="utf-8"
        )

        alerts = store.get_alerts(limit=1)
        assert len(alerts) == 1
        # Should be the most recent
        assert "2100.0" in alerts[0].message
