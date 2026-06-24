"""Trade Store — reads trade history from CSV files and computes P/L."""

from __future__ import annotations

import csv
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from src.dashboard.backend.models.pnl import DailyPnL, PnLResponse, WeeklyPnL
from src.dashboard.backend.models.trade import Trade

logger = logging.getLogger(__name__)

# File patterns to discover trade CSV files
TRADE_FILE_PATTERNS: list[str] = ["*_paper.csv", "*_trades.csv", "trades_history.csv"]


class _EquityRecord(NamedTuple):
    """Internal record for equity calculations."""

    ts: datetime
    price: float
    eth_balance: float
    usdc_balance: float


class TradeStore:
    """Reads trade history from CSV files in logs/ directory."""

    def __init__(self, logs_dir: Path | None = None) -> None:
        if logs_dir is None:
            logs_dir = Path(__file__).resolve().parents[4] / "logs"
        self._logs_dir = logs_dir

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_trades(self, limit: int = 50, bot: str | None = None) -> list[Trade]:
        """Return trades sorted by timestamp descending, optionally filtered by bot."""
        trades = self._load_all_trades()
        if bot is not None:
            trades = [t for t in trades if t.bot_name == bot]
        # Sort descending by timestamp
        trades.sort(key=lambda t: t.timestamp, reverse=True)
        return trades[:limit]

    def get_pnl(self, days: int = 7) -> PnLResponse:
        """Calculate daily and weekly P/L from equity records."""
        records = self._load_equity_records()
        if not records:
            return PnLResponse(
                daily_pnl=[],
                weekly_pnl=WeeklyPnL(
                    pnl_usd=0.0,
                    equity_start=0.0,
                    equity_end=0.0,
                    start_date="",
                    end_date="",
                ),
                data_available=False,
            )

        # Sort records by timestamp ascending for processing
        records.sort(key=lambda r: r.ts)

        daily_pnl = self._compute_daily_pnl(records, days)
        weekly_pnl = self._compute_weekly_pnl(records)

        return PnLResponse(
            daily_pnl=daily_pnl,
            weekly_pnl=weekly_pnl,
            data_available=True,
        )

    # ------------------------------------------------------------------
    # File Discovery
    # ------------------------------------------------------------------

    def _discover_trade_files(self) -> list[Path]:
        """Find all CSV files matching trade file patterns in logs/."""
        if not self._logs_dir.is_dir():
            return []

        found: set[Path] = set()
        for pattern in TRADE_FILE_PATTERNS:
            for path in self._logs_dir.glob(pattern):
                if path.is_file():
                    found.add(path)
        return sorted(found)

    # ------------------------------------------------------------------
    # CSV Parsing
    # ------------------------------------------------------------------

    def _load_all_trades(self) -> list[Trade]:
        """Load trades from all discovered CSV files."""
        trades: list[Trade] = []
        for csv_path in self._discover_trade_files():
            bot_name = self._derive_bot_name(csv_path)
            try:
                file_trades = self._parse_trade_file(csv_path, bot_name)
                trades.extend(file_trades)
            except Exception:
                logger.warning("Failed to parse trade file: %s", csv_path, exc_info=True)
        return trades

    def _parse_trade_file(self, path: Path, bot_name: str) -> list[Trade]:
        """Parse a single CSV file into Trade objects."""
        trades: list[Trade] = []
        try:
            with path.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    return trades
                headers = [h.strip() for h in reader.fieldnames]
                for row in reader:
                    try:
                        trade = self._row_to_trade(row, headers, bot_name)
                        if trade is not None:
                            trades.append(trade)
                    except Exception:
                        # Skip malformed rows
                        continue
        except Exception:
            logger.warning("Cannot read file: %s", path, exc_info=True)
        return trades

    def _row_to_trade(
        self, row: dict[str, str], headers: list[str], bot_name: str
    ) -> Trade | None:
        """Convert a CSV row to a Trade object based on detected column format."""
        # Determine timestamp field
        ts_raw = self._get_field(row, ["ts_utc", "timestamp"])
        if ts_raw is None:
            return None

        timestamp = self._parse_timestamp(ts_raw)
        if timestamp is None:
            return None

        # Determine price
        price = self._parse_float(self._get_field(row, ["price"]))
        if price is None or price <= 0:
            return None

        # Determine action and amount based on available columns
        action: str | None = None
        amount: float | None = None

        # Format 1: accumulator_paper.csv — has usd_in, eth_out (always buy)
        if "usd_in" in headers and "eth_out" in headers:
            action = "buy"
            amount = self._parse_float(self._get_field(row, ["eth_out"]))

        # Format 2: swing_paper.csv / scalp_paper.csv — has action, eth_delta
        elif "eth_delta" in headers and "action" in headers:
            action_raw = self._get_field(row, ["action"])
            if action_raw:
                action = action_raw.strip().lower()
            eth_delta = self._get_field(row, ["eth_delta"])
            if eth_delta is not None:
                # eth_delta can be "+0.123" or "-0.123"
                amount = abs(self._parse_float(eth_delta) or 0.0)

        # Format 3: rsi_divergence_trades.csv — has action, eth_amount
        elif "eth_amount" in headers and "action" in headers:
            action_raw = self._get_field(row, ["action"])
            if action_raw:
                action = action_raw.strip().lower()
            amount = self._parse_float(self._get_field(row, ["eth_amount"]))

        # Format 4: trades_history.csv (CsvTradeLogger) — has action, side, size_eth
        elif "size_eth" in headers and "action" in headers:
            action_raw = self._get_field(row, ["action", "side"])
            if action_raw:
                action = action_raw.strip().lower()
            amount = self._parse_float(self._get_field(row, ["size_eth"]))

        # Format 5: rsi_divergence_paper.csv — has direction, amount_out
        elif "direction" in headers and "amount_out" in headers:
            direction = self._get_field(row, ["direction"])
            if direction:
                action = direction.strip().lower()
            amount = self._parse_float(self._get_field(row, ["amount_out"]))

        # Format 6: ml_scalper_backtest_trades.csv — has action, eth (amount)
        elif "eth" in headers and "action" in headers:
            action_raw = self._get_field(row, ["action"])
            if action_raw:
                action = action_raw.strip().lower()
            amount = self._parse_float(self._get_field(row, ["eth"]))

        if action is None or amount is None or amount <= 0:
            return None

        total_value = price * amount

        return Trade(
            timestamp=timestamp,
            bot_name=bot_name,
            action=action,
            price=price,
            amount=amount,
            total_value=total_value,
        )

    # ------------------------------------------------------------------
    # Equity / P/L Calculation
    # ------------------------------------------------------------------

    def _load_equity_records(self) -> list[_EquityRecord]:
        """Load equity records from all discovered CSV files."""
        records: list[_EquityRecord] = []
        for csv_path in self._discover_trade_files():
            try:
                file_records = self._parse_equity_file(csv_path)
                records.extend(file_records)
            except Exception:
                logger.warning(
                    "Failed to parse equity from: %s", csv_path, exc_info=True
                )
        return records

    def _parse_equity_file(self, path: Path) -> list[_EquityRecord]:
        """Parse a CSV file for equity records (needs ts_utc/timestamp, price, eth_balance, usdc_balance)."""
        records: list[_EquityRecord] = []
        try:
            with path.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    return records
                headers = [h.strip() for h in reader.fieldnames]

                # Must have balance columns for equity calculation
                if "eth_balance" not in headers or "usdc_balance" not in headers:
                    return records

                for row in reader:
                    try:
                        record = self._row_to_equity_record(row)
                        if record is not None:
                            records.append(record)
                    except Exception:
                        continue
        except Exception:
            logger.warning("Cannot read equity file: %s", path, exc_info=True)
        return records

    def _row_to_equity_record(self, row: dict[str, str]) -> _EquityRecord | None:
        """Convert a CSV row to an equity record."""
        ts_raw = self._get_field(row, ["ts_utc", "timestamp"])
        if ts_raw is None:
            return None

        ts = self._parse_timestamp_dt(ts_raw)
        if ts is None:
            return None

        price = self._parse_float(self._get_field(row, ["price"]))
        eth_balance = self._parse_float(self._get_field(row, ["eth_balance"]))
        usdc_balance = self._parse_float(self._get_field(row, ["usdc_balance"]))

        if price is None or eth_balance is None or usdc_balance is None:
            return None
        if price <= 0:
            return None

        return _EquityRecord(
            ts=ts, price=price, eth_balance=eth_balance, usdc_balance=usdc_balance
        )

    def _compute_equity(self, record: _EquityRecord) -> float:
        """Compute equity: (eth_balance × price) + usdc_balance."""
        return (record.eth_balance * record.price) + record.usdc_balance

    def _compute_daily_pnl(
        self, records: list[_EquityRecord], days: int
    ) -> list[DailyPnL]:
        """Compute daily P/L for the requested number of days."""
        if not records:
            return []

        # Group records by UTC date
        by_date: dict[str, list[_EquityRecord]] = {}
        for rec in records:
            date_str = rec.ts.strftime("%Y-%m-%d")
            by_date.setdefault(date_str, []).append(rec)

        # Determine date range: last N days ending today (UTC)
        today = datetime.now(timezone.utc).date()
        date_range = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]

        daily_pnl: list[DailyPnL] = []
        last_known_equity: float | None = None

        # Find the last known equity before the date range starts
        range_start = date_range[0] if date_range else today
        for rec in records:
            if rec.ts.date() < range_start:
                last_known_equity = self._compute_equity(rec)

        for d in date_range:
            date_str = d.strftime("%Y-%m-%d")
            day_records = by_date.get(date_str, [])

            if day_records:
                # Sort by timestamp within the day
                day_records.sort(key=lambda r: r.ts)
                equity_start = self._compute_equity(day_records[0])
                equity_end = self._compute_equity(day_records[-1])
                pnl = equity_end - equity_start
                last_known_equity = equity_end
            else:
                # No records for this day — carry forward last known equity
                equity_val = last_known_equity if last_known_equity is not None else 0.0
                equity_start = equity_val
                equity_end = equity_val
                pnl = 0.0

            daily_pnl.append(
                DailyPnL(
                    date=date_str,
                    pnl_usd=round(pnl, 2),
                    equity_start=round(equity_start, 2),
                    equity_end=round(equity_end, 2),
                )
            )

        return daily_pnl

    def _compute_weekly_pnl(self, records: list[_EquityRecord]) -> WeeklyPnL:
        """Compute weekly P/L from Monday 00:00 UTC to latest record."""
        if not records:
            return WeeklyPnL(
                pnl_usd=0.0,
                equity_start=0.0,
                equity_end=0.0,
                start_date="",
                end_date="",
            )

        now = datetime.now(timezone.utc)
        # Find Monday 00:00 UTC of current week
        days_since_monday = now.weekday()  # Monday=0
        monday = (now - timedelta(days=days_since_monday)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        # Filter records from Monday onwards
        week_records = [r for r in records if r.ts >= monday]

        if week_records:
            week_records.sort(key=lambda r: r.ts)
            equity_start = self._compute_equity(week_records[0])
            equity_end = self._compute_equity(week_records[-1])
            pnl = equity_end - equity_start
            start_date = monday.strftime("%Y-%m-%d")
            end_date = week_records[-1].ts.strftime("%Y-%m-%d")
        else:
            # No records this week — find last known equity before Monday
            pre_monday = [r for r in records if r.ts < monday]
            if pre_monday:
                last_rec = max(pre_monday, key=lambda r: r.ts)
                equity_val = self._compute_equity(last_rec)
            else:
                equity_val = 0.0
            equity_start = equity_val
            equity_end = equity_val
            pnl = 0.0
            start_date = monday.strftime("%Y-%m-%d")
            end_date = now.strftime("%Y-%m-%d")

        return WeeklyPnL(
            pnl_usd=round(pnl, 2),
            equity_start=round(equity_start, 2),
            equity_end=round(equity_end, 2),
            start_date=start_date,
            end_date=end_date,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _derive_bot_name(csv_path: Path) -> str:
        """Derive bot name from CSV filename.

        Examples:
            accumulator_paper.csv → accumulator
            rsi_divergence_trades.csv → rsi_divergence
            swing_paper.csv → swing
            trades_history.csv → trades_history
            ml_scalper_backtest_trades.csv → ml_scalper_backtest
        """
        stem = csv_path.stem  # filename without extension
        for suffix in ("_paper", "_trades"):
            if stem.endswith(suffix):
                return stem[: -len(suffix)]
        return stem

    @staticmethod
    def _get_field(row: dict[str, str], candidates: list[str]) -> str | None:
        """Get the first matching field from a row."""
        for key in candidates:
            if key in row and row[key].strip():
                return row[key].strip()
        return None

    @staticmethod
    def _parse_float(value: str | None) -> float | None:
        """Parse a float value, handling +/- prefixes."""
        if value is None:
            return None
        try:
            return float(value.replace("+", ""))
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _parse_timestamp(raw: str) -> str | None:
        """Parse timestamp to ISO 8601 UTC string."""
        dt = TradeStore._parse_timestamp_dt(raw)
        if dt is None:
            return None
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _parse_timestamp_dt(raw: str) -> datetime | None:
        """Parse timestamp string to datetime (UTC)."""
        if not raw:
            return None

        # Try Unix timestamp (integer seconds)
        try:
            ts_int = int(raw)
            return datetime.fromtimestamp(ts_int, tz=timezone.utc)
        except (ValueError, OSError):
            pass

        # Try ISO 8601 formats
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S",
        ):
            try:
                dt = datetime.strptime(raw, fmt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except ValueError:
                continue

        return None
