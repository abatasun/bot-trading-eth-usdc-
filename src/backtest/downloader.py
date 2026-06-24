"""Historical data downloader for the backtesting engine.

Downloads 4H OHLCV candle data and funding rate data from Binance APIs
for all supported assets. Supports:
- Async concurrent downloads with configurable concurrency (semaphore)
- Binance spot API pagination (max 1000 candles per request)
- Binance Futures funding rate API pagination (max 1000 entries per request)
- Incremental download (only fetch data newer than existing CSV)
- Exponential backoff retry (max 3 retries, initial 1s delay)
- Zero-candle response handling with warning log

Requirements: 1.1, 1.2, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 2.1, 2.2, 2.3, 2.4, 2.5
"""

from __future__ import annotations

import asyncio
import csv
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

from src.backtest.data_models import DownloadResult

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

BINANCE_SPOT_BASE = "https://api.binance.com"
BINANCE_FAPI_BASE = "https://fapi.binance.com"

KLINES_ENDPOINT = "/api/v3/klines"
FUNDING_RATE_ENDPOINT = "/fapi/v1/fundingRate"

MAX_KLINES_PER_REQUEST = 1000
MAX_FUNDING_PER_REQUEST = 1000

# Retry configuration
MAX_RETRIES = 3
INITIAL_RETRY_DELAY_S = 1.0

# Rate limiting delay between paginated requests
REQUEST_DELAY_S = 0.2

# Default output directory
DEFAULT_OUTPUT_DIR = "data/backtest"

# Candle CSV columns
CANDLE_CSV_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]

# Funding rate CSV columns
FUNDING_CSV_COLUMNS = ["timestamp", "funding_rate", "mark_price"]


# ── Helper functions ──────────────────────────────────────────────────────────


def _iso_to_ms(date_str: str) -> int:
    """Convert ISO 8601 date string (YYYY-MM-DD) to Unix milliseconds (UTC midnight)."""
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _ms_to_iso(ms: int) -> str:
    """Convert Unix milliseconds to ISO 8601 date string."""
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return dt.strftime("%Y-%m-%d")


def _get_last_timestamp_from_csv(filepath: Path) -> int | None:
    """Read the last timestamp from an existing CSV file.

    Returns the last timestamp as Unix milliseconds, or None if file
    doesn't exist or is empty (no data rows).
    """
    if not filepath.exists():
        return None

    last_ts = None
    try:
        with open(filepath, "r", newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header is None:
                return None
            for row in reader:
                if row:
                    last_ts = int(row[0])
    except (OSError, ValueError, StopIteration):
        return None

    return last_ts


def _append_candles_to_csv(filepath: Path, rows: list[list]) -> None:
    """Append candle rows to CSV file, creating with header if needed."""
    file_exists = filepath.exists() and filepath.stat().st_size > 0
    filepath.parent.mkdir(parents=True, exist_ok=True)

    mode = "a" if file_exists else "w"
    with open(filepath, mode, newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(CANDLE_CSV_COLUMNS)
        writer.writerows(rows)


def _append_funding_to_csv(filepath: Path, rows: list[list]) -> None:
    """Append funding rate rows to CSV file, creating with header if needed."""
    file_exists = filepath.exists() and filepath.stat().st_size > 0
    filepath.parent.mkdir(parents=True, exist_ok=True)

    mode = "a" if file_exists else "w"
    with open(filepath, mode, newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(FUNDING_CSV_COLUMNS)
        writer.writerows(rows)


async def _fetch_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    params: dict,
) -> list | None:
    """Fetch JSON from URL with exponential backoff retry.

    Returns parsed JSON (list) on success, or None after all retries exhausted.
    Implements: max 3 retries, initial 1s delay, exponential backoff.
    """
    delay = INITIAL_RETRY_DELAY_S

    for attempt in range(MAX_RETRIES + 1):
        try:
            timeout = aiohttp.ClientTimeout(total=30)
            async with session.get(url, params=params, timeout=timeout) as resp:
                if resp.status == 200:
                    return await resp.json()

                # Rate limit or server error — retry
                if resp.status in (429, 418, 500, 502, 503):
                    logger.warning(
                        "API returned status %d (attempt %d/%d), retrying in %.1fs",
                        resp.status,
                        attempt + 1,
                        MAX_RETRIES + 1,
                        delay,
                    )
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(delay)
                        delay *= 2
                        continue
                    return None

                # Other client errors — don't retry
                logger.error("API returned status %d, not retrying", resp.status)
                return None

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning(
                "Request failed (attempt %d/%d): %s",
                attempt + 1,
                MAX_RETRIES + 1,
                e,
            )
            if attempt < MAX_RETRIES:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            return None

    return None


# ── Candle download ───────────────────────────────────────────────────────────


async def _download_candles_for_asset(
    session: aiohttp.ClientSession,
    asset: str,
    start_ms: int,
    end_ms: int,
    output_dir: str,
    semaphore: asyncio.Semaphore,
) -> DownloadResult:
    """Download 4H candle data for a single asset with pagination.

    Uses Binance spot API: GET /api/v3/klines
    Trading pair format: {SYMBOL}USDT
    """
    async with semaphore:
        symbol = f"{asset.upper()}USDT"
        filepath = Path(output_dir) / f"{asset.lower()}_4h.csv"

        # Incremental download: check last timestamp in existing CSV
        last_ts = _get_last_timestamp_from_csv(filepath)
        effective_start = last_ts + 1 if last_ts is not None else start_ms

        if effective_start >= end_ms:
            logger.info(
                "%s: CSV already up to date (last_ts=%s, end=%s)",
                asset,
                _ms_to_iso(last_ts) if last_ts else "N/A",
                _ms_to_iso(end_ms),
            )
            return DownloadResult(
                asset=asset,
                candles_downloaded=0,
                date_range=(_ms_to_iso(effective_start), _ms_to_iso(end_ms)),
                status="ok",
                message="Already up to date",
            )

        url = f"{BINANCE_SPOT_BASE}{KLINES_ENDPOINT}"
        all_rows: list[list] = []
        current_start = effective_start
        total_fetched = 0

        while current_start < end_ms:
            params = {
                "symbol": symbol,
                "interval": "4h",
                "startTime": str(current_start),
                "endTime": str(end_ms),
                "limit": str(MAX_KLINES_PER_REQUEST),
            }

            data = await _fetch_with_retry(session, url, params)

            if data is None:
                # API error after retries
                logger.error(
                    "%s: Failed to fetch candles after %d retries",
                    asset,
                    MAX_RETRIES,
                )
                # Save whatever we have so far
                if all_rows:
                    _append_candles_to_csv(filepath, all_rows)
                    logger.info(
                        "%s: Saved %d candles before error",
                        asset,
                        len(all_rows),
                    )
                return DownloadResult(
                    asset=asset,
                    candles_downloaded=len(all_rows),
                    date_range=(
                        _ms_to_iso(effective_start),
                        _ms_to_iso(end_ms),
                    ),
                    status="error",
                    message=f"API error after {MAX_RETRIES} retries",
                )

            if not data:
                # Zero candles returned — no more data available
                if total_fetched == 0:
                    logger.warning(
                        "%s: Binance returned zero candles for date range %s to %s",
                        asset,
                        _ms_to_iso(effective_start),
                        _ms_to_iso(end_ms),
                    )
                    return DownloadResult(
                        asset=asset,
                        candles_downloaded=0,
                        date_range=(
                            _ms_to_iso(effective_start),
                            _ms_to_iso(end_ms),
                        ),
                        status="no_data",
                        message="No candle data available for this date range",
                    )
                break

            # Parse kline data: [open_time, open, high, low, close, volume, ...]
            for kline in data:
                row = [
                    int(kline[0]),       # timestamp (open time, Unix ms)
                    str(kline[1]),       # open
                    str(kline[2]),       # high
                    str(kline[3]),       # low
                    str(kline[4]),       # close
                    str(kline[5]),       # volume
                ]
                all_rows.append(row)

            total_fetched += len(data)

            # Move cursor forward past the last candle
            last_kline_ts = int(data[-1][0])
            current_start = last_kline_ts + 1

            # If we got fewer than the limit, we've reached the end
            if len(data) < MAX_KLINES_PER_REQUEST:
                break

            # Rate limiting between paginated requests
            await asyncio.sleep(REQUEST_DELAY_S)

        # Save all fetched data
        if all_rows:
            _append_candles_to_csv(filepath, all_rows)

        date_start = _ms_to_iso(effective_start)
        date_end = _ms_to_iso(int(all_rows[-1][0])) if all_rows else _ms_to_iso(end_ms)

        logger.info(
            "%s: Downloaded %d candles covering %s to %s",
            asset,
            len(all_rows),
            date_start,
            date_end,
        )

        return DownloadResult(
            asset=asset,
            candles_downloaded=len(all_rows),
            date_range=(date_start, date_end),
            status="ok",
        )


# ── Funding rate download ─────────────────────────────────────────────────────


async def _download_funding_for_asset(
    session: aiohttp.ClientSession,
    asset: str,
    start_ms: int,
    end_ms: int,
    output_dir: str,
    semaphore: asyncio.Semaphore,
) -> DownloadResult:
    """Download funding rate data for a single asset with pagination.

    Uses Binance Futures API: GET /fapi/v1/fundingRate
    Perpetual contract format: {SYMBOL}USDT
    """
    async with semaphore:
        symbol = f"{asset.upper()}USDT"
        filepath = Path(output_dir) / f"{asset.lower()}_funding.csv"

        # Incremental download: check last timestamp in existing CSV
        last_ts = _get_last_timestamp_from_csv(filepath)
        effective_start = last_ts + 1 if last_ts is not None else start_ms

        if effective_start >= end_ms:
            logger.info(
                "%s: Funding CSV already up to date",
                asset,
            )
            return DownloadResult(
                asset=asset,
                candles_downloaded=0,
                date_range=(_ms_to_iso(effective_start), _ms_to_iso(end_ms)),
                status="ok",
                message="Already up to date",
            )

        url = f"{BINANCE_FAPI_BASE}{FUNDING_RATE_ENDPOINT}"
        all_rows: list[list] = []
        current_start = effective_start
        total_fetched = 0

        while current_start < end_ms:
            params = {
                "symbol": symbol,
                "startTime": str(current_start),
                "endTime": str(end_ms),
                "limit": str(MAX_FUNDING_PER_REQUEST),
            }

            data = await _fetch_with_retry(session, url, params)

            if data is None:
                # API error after retries
                logger.error(
                    "%s: Failed to fetch funding rates after %d retries",
                    asset,
                    MAX_RETRIES,
                )
                if all_rows:
                    _append_funding_to_csv(filepath, all_rows)
                return DownloadResult(
                    asset=asset,
                    candles_downloaded=len(all_rows),
                    date_range=(
                        _ms_to_iso(effective_start),
                        _ms_to_iso(end_ms),
                    ),
                    status="error",
                    message=f"API error after {MAX_RETRIES} retries",
                )

            if not data:
                # No more data
                if total_fetched == 0:
                    logger.warning(
                        "%s: No funding rate data available (possibly no futures contract)",
                        asset,
                    )
                    return DownloadResult(
                        asset=asset,
                        candles_downloaded=0,
                        date_range=(
                            _ms_to_iso(effective_start),
                            _ms_to_iso(end_ms),
                        ),
                        status="no_data",
                        message="No funding rate data available (delisted or no futures contract)",
                    )
                break

            # Parse funding rate data
            for entry in data:
                row = [
                    int(entry["fundingTime"]),       # timestamp (Unix ms)
                    str(entry["fundingRate"]),       # funding_rate
                    str(entry.get("markPrice", "")), # mark_price
                ]
                all_rows.append(row)

            total_fetched += len(data)

            # Move cursor forward past the last entry
            last_entry_ts = int(data[-1]["fundingTime"])
            current_start = last_entry_ts + 1

            # If we got fewer than the limit, we've reached the end
            if len(data) < MAX_FUNDING_PER_REQUEST:
                break

            # Rate limiting between paginated requests
            await asyncio.sleep(REQUEST_DELAY_S)

        # Save all fetched data
        if all_rows:
            _append_funding_to_csv(filepath, all_rows)

        date_start = _ms_to_iso(effective_start)
        date_end = _ms_to_iso(int(all_rows[-1][0])) if all_rows else _ms_to_iso(end_ms)

        logger.info(
            "%s: Downloaded %d funding rate entries covering %s to %s",
            asset,
            len(all_rows),
            date_start,
            date_end,
        )

        return DownloadResult(
            asset=asset,
            candles_downloaded=len(all_rows),
            date_range=(date_start, date_end),
            status="ok",
        )


# ── Public API ────────────────────────────────────────────────────────────────


async def download_candles(
    assets: list[str],
    start_date: str,
    end_date: str,
    concurrency: int = 3,
    output_dir: str = DEFAULT_OUTPUT_DIR,
) -> list[DownloadResult]:
    """Download 4H OHLCV candle data from Binance spot API for multiple assets.

    Parameters
    ----------
    assets : list[str]
        List of asset symbols (e.g., ["ETH", "BTC", "SOL"]).
    start_date : str
        Start date in ISO 8601 format (YYYY-MM-DD).
    end_date : str
        End date in ISO 8601 format (YYYY-MM-DD).
    concurrency : int
        Maximum number of concurrent downloads (default 3).
    output_dir : str
        Directory to save CSV files (default "data/backtest").

    Returns
    -------
    list[DownloadResult]
        Results for each asset download attempt.

    Raises
    ------
    ValueError
        If start_date > end_date or dates are not valid ISO 8601.
    """
    # Validate dates
    try:
        start_ms = _iso_to_ms(start_date)
        end_ms = _iso_to_ms(end_date)
    except ValueError as e:
        raise ValueError(
            f"Invalid date format. Use YYYY-MM-DD. Error: {e}"
        ) from e

    if start_ms > end_ms:
        raise ValueError(
            f"start_date ({start_date}) must not be after end_date ({end_date})"
        )

    # Ensure output directory exists
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    semaphore = asyncio.Semaphore(concurrency)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        tasks = [
            _download_candles_for_asset(
                session, asset, start_ms, end_ms, output_dir, semaphore
            )
            for asset in assets
        ]
        results = await asyncio.gather(*tasks)

    return list(results)


async def download_funding_rates(
    assets: list[str],
    start_date: str,
    end_date: str,
    concurrency: int = 3,
    output_dir: str = DEFAULT_OUTPUT_DIR,
) -> list[DownloadResult]:
    """Download funding rate data from Binance Futures API for multiple assets.

    Parameters
    ----------
    assets : list[str]
        List of asset symbols (e.g., ["ETH", "BTC", "SOL"]).
    start_date : str
        Start date in ISO 8601 format (YYYY-MM-DD).
    end_date : str
        End date in ISO 8601 format (YYYY-MM-DD).
    concurrency : int
        Maximum number of concurrent downloads (default 3).
    output_dir : str
        Directory to save CSV files (default "data/backtest").

    Returns
    -------
    list[DownloadResult]
        Results for each asset download attempt.

    Raises
    ------
    ValueError
        If start_date > end_date or dates are not valid ISO 8601.
    """
    # Validate dates
    try:
        start_ms = _iso_to_ms(start_date)
        end_ms = _iso_to_ms(end_date)
    except ValueError as e:
        raise ValueError(
            f"Invalid date format. Use YYYY-MM-DD. Error: {e}"
        ) from e

    if start_ms > end_ms:
        raise ValueError(
            f"start_date ({start_date}) must not be after end_date ({end_date})"
        )

    # Ensure output directory exists
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    semaphore = asyncio.Semaphore(concurrency)

    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        tasks = [
            _download_funding_for_asset(
                session, asset, start_ms, end_ms, output_dir, semaphore
            )
            for asset in assets
        ]
        results = await asyncio.gather(*tasks)

    return list(results)
