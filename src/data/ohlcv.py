"""OHLCV fetchers: GeckoTerminal (primary) & DexScreener (fallback).
PERBAIKAN:
- Tambah retry otomatis dengan exponential backoff untuk error 429
- Tambah delay antar request agar tidak kena rate limit
- CoinGecko: kurangi days request agar lebih ringan
- Tambah cache sederhana agar tidak request ulang data yang sama
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Literal, Optional, Tuple

import aiohttp

from ..models import Candle

logger = logging.getLogger(__name__)

Timeframe = Literal["1m", "3m", "5m", "15m", "30m", "1h", "4h"]

# Cache sederhana: simpan hasil request terakhir
_cache: Dict[str, Tuple[float, List[Candle]]] = {}
_CACHE_TTL = 1800  # 30 menit (patch 2026-06-17: reduce CoinGecko 429 errors)


def _gt_pool_meta(payload: dict) -> tuple[dict, dict]:
    meta = payload.get("meta") or {}
    return (meta.get("base") or {}, meta.get("quote") or {})


def _gt_ohlcv_is_usdc_stable_chart(base: dict, quote: dict) -> bool:
    bsym = (base.get("symbol") or "").upper()
    qsym = (quote.get("symbol") or "").upper()
    return bsym == "USDC" and ("WETH" in qsym or "ETH" in qsym)


def _aggregate_hourly_to_4h(hourly: List[Candle]) -> List[Candle]:
    out: List[Candle] = []
    buf: List[Candle] = []
    for c in hourly:
        buf.append(c)
        if len(buf) == 4:
            o = buf[0].open
            cl = buf[-1].close
            hi = max(x.high for x in buf)
            lo = min(x.low for x in buf)
            vol = sum(x.volume for x in buf)
            ts = buf[-1].ts
            out.append(Candle(ts=ts, open=o, high=hi, low=lo, close=cl, volume=vol))
            buf = []
    return out


async def _get_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    params: dict,
    headers: dict,
    timeout: aiohttp.ClientTimeout,
    max_retries: int = 4,
    base_delay: float = 15.0,
) -> dict:
    """GET request dengan retry otomatis saat kena 429 rate limit."""
    import ssl as _ssl
    _ctx = _ssl.create_default_context()
    _ctx.check_hostname = False
    _ctx.verify_mode = _ssl.CERT_NONE
    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            async with session.get(
                url, params=params, headers=headers, timeout=timeout, ssl=_ctx
            ) as resp:
                if resp.status == 429:
                    wait = base_delay * (2 ** attempt)  # 15s, 30s, 60s, 120s
                    logger.warning(
                        "Rate limit 429 dari %s — tunggu %.0f detik (attempt %d/%d)...",
                        url.split("/")[2], wait, attempt + 1, max_retries,
                    )
                    await asyncio.sleep(wait)
                    continue
                resp.raise_for_status()
                return await resp.json()
        except aiohttp.ClientResponseError as e:
            if e.status == 429:
                wait = base_delay * (2 ** attempt)
                logger.warning(
                    "Rate limit 429 — tunggu %.0f detik (attempt %d/%d)...",
                    wait, attempt + 1, max_retries,
                )
                await asyncio.sleep(wait)
                last_err = e
                continue
            raise
        except asyncio.TimeoutError:
            wait = 5.0 * (attempt + 1)
            logger.warning("Timeout — retry dalam %.0f detik...", wait)
            await asyncio.sleep(wait)
            last_err = Exception("Timeout")
            continue

    raise last_err or Exception(f"Gagal setelah {max_retries} percobaan")


async def fetch_coingecko_eth_usd(
    session: aiohttp.ClientSession,
    timeframe: Timeframe,
    limit: int,
) -> List[Candle]:
    """Harga ETH dalam USD (hourly), agregasi 4H jika diminta.
    PERBAIKAN: kurangi days & tambah retry otomatis.
    """
    cache_key = f"coingecko_{timeframe}_{limit}"
    now = time.time()
    if cache_key in _cache:
        cached_at, cached_data = _cache[cache_key]
        if now - cached_at < _CACHE_TTL:
            logger.debug("Pakai cache CoinGecko (%s)", timeframe)
            return cached_data

    url = "https://api.coingecko.com/api/v3/coins/ethereum/market_chart"

    # PERBAIKAN: kurangi days — minta lebih sedikit agar tidak kena rate limit
    # CoinGecko free tier: hourly granularity otomatis untuk 2-90 hari.
    # Cap 90 hari = ~2160 candle 1H, cukup untuk walk-forward yang layak.
    days = min(90, max(4, limit // 20 + 3))
    params = {"vs_currency": "usd", "days": str(days), "interval": "hourly"}
    headers = {
        "User-Agent": "eth-usdc-base-bot/1.0 (paper-trading)",
        "Accept": "application/json",
    }

    logger.debug("CoinGecko request: days=%d untuk %d candle %s", days, limit, timeframe)

    data = await _get_with_retry(
        session, url, params, headers,
        timeout=aiohttp.ClientTimeout(total=60),
        max_retries=4,
        base_delay=15.0,
    )

    prices = data.get("prices") or []
    vols = data.get("total_volumes") or []
    vol_map = {int(t): float(v) for t, v in vols}
    hourly: List[Candle] = []
    for t_ms, price in prices:
        t_ms_i = int(t_ms)
        ts = t_ms_i // 1000
        p = float(price)
        v = vol_map.get(t_ms_i, 0.0)
        hourly.append(Candle(ts=ts, open=p, high=p, low=p, close=p, volume=v))
    hourly.sort(key=lambda x: x.ts)

    if timeframe == "4h":
        merged = _aggregate_hourly_to_4h(hourly)
    else:
        merged = hourly
    if len(merged) > limit:
        merged = merged[-limit:]

    # Simpan ke cache
    _cache[cache_key] = (now, merged)
    logger.debug("CoinGecko: dapat %d candle %s", len(merged), timeframe)

    # Delay kecil setelah request CoinGecko agar tidak langsung request lagi
    await asyncio.sleep(1.5)

    return merged


def _merge_pool_volume(eth_candles: List[Candle], pool_candles: List[Candle]) -> List[Candle]:
    """Tempel volume dari candle pool Gecko (USD pool) ke candle harga ETH."""
    vol_by_ts = {c.ts: c.volume for c in pool_candles}

    def nearest_vol(ts: int) -> float:
        if ts in vol_by_ts:
            return vol_by_ts[ts]
        for d in (3600, -3600, 7200, -7200):
            if ts + d in vol_by_ts:
                return vol_by_ts[ts + d]
        return 0.0

    out: List[Candle] = []
    for c in eth_candles:
        v = nearest_vol(c.ts)
        if v <= 0:
            v = c.volume
        out.append(
            Candle(ts=c.ts, open=c.open, high=c.high, low=c.low, close=c.close, volume=v)
        )
    return out


def _parse_gt_candles(payload: dict, timeframe: Timeframe) -> List[Candle]:
    """Parse GeckoTerminal v2 OHLCV response."""
    data = payload.get("data") or {}
    attrs = data.get("attributes") or {}
    ohlcv_list = attrs.get("ohlcv_list") or data.get("ohlcv_list") or []
    out: List[Candle] = []
    for row in ohlcv_list:
        if not row or len(row) < 6:
            continue
        ts, o, h, l, c, v = (
            row[0], float(row[1]), float(row[2]),
            float(row[3]), float(row[4]), float(row[5]),
        )
        out.append(Candle(ts=int(ts), open=o, high=h, low=l, close=c, volume=v))
    out.sort(key=lambda x: x.ts)
    return out


async def fetch_geckoterminal(
    session: aiohttp.ClientSession,
    pool_address: str,
    timeframe: Timeframe,
    limit: int = 200,
) -> List[Candle]:
    pool = pool_address.lower()
    url = f"https://api.geckoterminal.com/api/v2/networks/base/pools/{pool}/ohlcv/hour"

    if timeframe == "4h":
        params = {"aggregate": "4", "limit": str(min(limit, 200)), "currency": "usd"}
    else:
        params = {"aggregate": "1", "limit": str(min(limit, 400)), "currency": "usd"}

    headers = {"User-Agent": "eth-usdc-base-bot/1.0 (+https://github.com)"}

    payload = await _get_with_retry(
        session, url, params, headers,
        timeout=aiohttp.ClientTimeout(total=30),
        max_retries=3,
        base_delay=5.0,
    )

    # Delay kecil setelah GeckoTerminal agar tidak langsung hit CoinGecko
    await asyncio.sleep(1.0)

    base_m, quote_m = _gt_pool_meta(payload)
    if _gt_ohlcv_is_usdc_stable_chart(base_m, quote_m):
        logger.info(
            "GeckoTerminal: OHLC pool = USDC~1 USD; memakai CoinGecko ETH/USD "
            "(%s: volume dari pool jika timestamp cocok).", timeframe
        )
        pool_candles = _parse_gt_candles(payload, timeframe)
        eth_candles = await fetch_coingecko_eth_usd(session, timeframe, limit)
        if timeframe == "1h":
            aligned = _trim_to_common_tail(eth_candles, pool_candles, limit)
            if aligned:
                eth_part, pool_part = aligned
                return _merge_pool_volume(eth_part, pool_part)
        return eth_candles

    return _parse_gt_candles(payload, timeframe)


def _trim_to_common_tail(
    eth: List[Candle], pool: List[Candle], limit: int
) -> tuple[List[Candle], List[Candle]] | None:
    if not eth or not pool:
        return None
    pool_ts = {c.ts for c in pool}
    eth_filtered = [c for c in eth if c.ts in pool_ts]
    if len(eth_filtered) < max(30, min(limit, 50)):
        return None
    eth_filtered = eth_filtered[-limit:]
    pool_map = {c.ts: c for c in pool}
    pool_aligned = [pool_map[c.ts] for c in eth_filtered if c.ts in pool_map]
    eth_aligned = [c for c in eth_filtered if c.ts in pool_map]
    if len(eth_aligned) != len(pool_aligned):
        return None
    return eth_aligned, pool_aligned


async def fetch_binance(
    session: aiohttp.ClientSession,
    timeframe: Timeframe,
    limit: int = 200,
) -> List[Candle]:
    """Fetch OHLCV dari Binance public API (ETHUSDC spot)."""
    return await _fetch_binance_symbol(session, "ETHUSDC", timeframe, limit)


async def fetch_binance_btc(
    session: aiohttp.ClientSession,
    timeframe: Timeframe,
    limit: int = 250,
) -> List[Candle]:
    """Fetch OHLCV BTC/USDT dari Binance untuk cross-pair signal.

    Default limit 250 cukup untuk EMA200 + RSI14 + buffer.
    Cache TTL = TTL umum (default 60s).
    """
    return await _fetch_binance_symbol(session, "BTCUSDT", timeframe, limit)


async def _fetch_binance_symbol(
    session: aiohttp.ClientSession,
    symbol: str,
    timeframe: Timeframe,
    limit: int,
) -> List[Candle]:
    """Internal: fetch klines dari Binance untuk symbol manapun.

    Binance memberikan candle ASLI (open/high/low/close berbeda) — jauh
    lebih informatif daripada CoinGecko yang hanya titik harga.
    Tidak butuh API key untuk endpoint public klines.
    """
    cache_key = f"binance_{symbol}_{timeframe}_{limit}"
    now = time.time()
    if cache_key in _cache:
        cached_at, cached_data = _cache[cache_key]
        if now - cached_at < _CACHE_TTL:
            logger.debug("Pakai cache Binance (%s %s)", symbol, timeframe)
            return cached_data

    url = "https://api.binance.com/api/v3/klines"
    interval = "1h" if timeframe == "1h" else "4h" if timeframe == "4h" else timeframe
    # Binance max 1000 per request
    req_limit = min(limit, 1000)
    params = {
        "symbol": symbol,
        "interval": interval,
        "limit": str(req_limit),
    }
    headers = {
        "User-Agent": "eth-usdc-base-bot/1.0 (paper-trading)",
    }

    logger.debug("Binance request: %s %s limit=%d", symbol, interval, req_limit)

    data = await _get_with_retry(
        session, url, params, headers,
        timeout=aiohttp.ClientTimeout(total=30),
        max_retries=3,
        base_delay=5.0,
    )

    # Binance klines format: [open_time, open, high, low, close, volume, close_time, ...]
    candles: List[Candle] = []
    for row in data:
        if not row or len(row) < 6:
            continue
        ts = int(row[0]) // 1000  # open_time ms -> seconds
        o = float(row[1])
        h = float(row[2])
        l = float(row[3])
        c = float(row[4])
        v = float(row[5])  # base asset volume
        # Konversi volume base ke volume USD (approx) untuk konsistensi
        v_usd = v * c
        candles.append(Candle(ts=ts, open=o, high=h, low=l, close=c, volume=v_usd))

    candles.sort(key=lambda x: x.ts)

    # Simpan ke cache
    _cache[cache_key] = (now, candles)
    logger.debug("Binance: dapat %d candle %s %s", len(candles), symbol, timeframe)

    # Delay kecil agar tidak spam
    await asyncio.sleep(0.5)

    return candles


def _validate_candle(c: Candle) -> bool:
    """Validate a single candle: open/high/low/close > 0 and high >= low."""
    return (
        c.open > 0
        and c.high > 0
        and c.low > 0
        and c.close > 0
        and c.high >= c.low
    )


async def fetch_binance_5m(
    session: aiohttp.ClientSession,
    limit: int = 1468,
) -> List[Candle]:
    """Fetch 5-minute ETHUSDC candles from Binance with pagination.

    Binance max 1000 candles per request, so we issue 2 paginated requests
    using endTime to fetch older candles first, then newer ones.
    Validates each candle and discards invalid ones.
    Raises if fewer than `limit` valid candles remain after validation.
    """
    cache_key = f"binance_5m_ETHUSDC_{limit}"
    now = time.time()
    if cache_key in _cache:
        cached_at, cached_data = _cache[cache_key]
        if now - cached_at < _CACHE_TTL:
            logger.debug("Pakai cache Binance 5m ETHUSDC")
            return cached_data

    url = "https://api.binance.com/api/v3/klines"
    headers = {"User-Agent": "eth-usdc-base-bot/1.0 (paper-trading)"}
    timeout = aiohttp.ClientTimeout(total=30)

    # First request: most recent 1000 candles (no startTime/endTime → latest)
    params_1 = {
        "symbol": "ETHUSDC",
        "interval": "5m",
        "limit": "1000",
    }

    logger.debug("Binance 5m request 1/2: latest 1000 candles")
    data_1 = await _get_with_retry(
        session, url, params_1, headers,
        timeout=timeout, max_retries=3, base_delay=5.0,
    )

    # Parse first batch to find the earliest timestamp
    candles_raw: List[list] = list(data_1) if data_1 else []
    if not candles_raw:
        raise Exception("Binance 5m: first request returned empty data")

    earliest_ts_ms = int(candles_raw[0][0])  # open_time of oldest candle in batch 1

    # Second request: fetch candles before the earliest of batch 1
    # endTime is exclusive, so use earliest_ts_ms - 1 to avoid overlap
    remaining = limit - len(candles_raw) + 28  # extra buffer for validation losses
    req2_limit = min(max(remaining + 50, 0), 1000)  # clamp to [0, 1000]

    # If first batch already has enough candles, skip second request
    if remaining <= 0 or req2_limit <= 0:
        all_raw = candles_raw
    else:
        params_2 = {
            "symbol": "ETHUSDC",
            "interval": "5m",
            "limit": str(req2_limit),
            "endTime": str(earliest_ts_ms - 1),
        }

        logger.debug(
            "Binance 5m request 2/2: %d candles before ts=%d",
            req2_limit, earliest_ts_ms,
        )

        await asyncio.sleep(0.3)  # small delay between requests

        data_2 = await _get_with_retry(
            session, url, params_2, headers,
            timeout=timeout, max_retries=3, base_delay=5.0,
        )

        # Combine: older candles first, then newer
        all_raw = list(data_2) + candles_raw if data_2 else candles_raw

    # Parse into Candle objects
    candles: List[Candle] = []
    for row in all_raw:
        if not row or len(row) < 6:
            continue
        ts = int(row[0]) // 1000  # open_time ms -> seconds
        o = float(row[1])
        h = float(row[2])
        l = float(row[3])
        c = float(row[4])
        v = float(row[5])
        v_usd = v * c  # convert base volume to USD
        candle = Candle(ts=ts, open=o, high=h, low=l, close=c, volume=v_usd)
        # Validate candle
        if _validate_candle(candle):
            candles.append(candle)

    candles.sort(key=lambda x: x.ts)

    # Reject dataset if fewer than limit valid candles
    if len(candles) < limit:
        raise Exception(
            f"Binance 5m: only {len(candles)} valid candles after validation, "
            f"need at least {limit}"
        )

    # Trim to most recent `limit` candles
    candles = candles[-limit:]

    # Cache result
    _cache[cache_key] = (now, candles)
    logger.debug("Binance 5m: got %d valid candles", len(candles))

    await asyncio.sleep(0.5)
    return candles


async def fetch_dexscreener(
    session: aiohttp.ClientSession,
    pair_path: str,
    timeframe: Timeframe,
) -> List[Candle]:
    base = "https://api.dexscreener.com/latest/dex/candles"
    path = pair_path.strip("/")
    if path.startswith("http"):
        url = path
    else:
        url = f"{base}/{path}/{timeframe}"
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        resp.raise_for_status()
        payload = await resp.json()
    candles_raw = (payload.get("candles") or {}).get("candles") or payload.get("candles") or []
    if isinstance(candles_raw, dict):
        candles_raw = candles_raw.get("candles") or []
    out: List[Candle] = []
    for c in candles_raw:
        if isinstance(c, (list, tuple)) and len(c) >= 6:
            ts, o, h, l, cl, v = c[0], float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5])
        elif isinstance(c, dict):
            ts = int(c.get("time", c.get("timestamp", 0)))
            o, h, l, cl = float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"])
            v = float(c.get("volume", c.get("volumeUsd", 0)))
        else:
            continue
        out.append(Candle(ts=ts, open=o, high=h, low=l, close=cl, volume=v))
    out.sort(key=lambda x: x.ts)
    return out


class OHLCVClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        pool_address: str,
        provider: Literal["geckoterminal", "dexscreener", "binance"],
        dexscreener_pair_path: str = "",
    ):
        self.session = session
        self.pool_address = pool_address
        self.provider = provider
        self.dexscreener_pair_path = dexscreener_pair_path

    async def get_5m(self, limit: int = 1468) -> List[Candle]:
        """Fetch 5-minute candles with fallback chain: Binance → GeckoTerminal → DexScreener.

        Fetches at least `limit` valid candles (default 1468 = 1440 lookback + 28 RSI warmup).
        Validates candles and rejects dataset if fewer than `limit` remain after validation.
        """
        # Try Binance first (primary source for 5m)
        try:
            candles = await fetch_binance_5m(self.session, limit)
            logger.info("OHLCV 5m: got %d candles from Binance", len(candles))
            return candles
        except Exception as e:
            logger.warning("Binance 5m failed: %s — fallback to GeckoTerminal", e)

        # Fallback 1: GeckoTerminal
        try:
            candles = await fetch_geckoterminal(
                self.session, self.pool_address, "5m", limit
            )
            # Validate candles from GeckoTerminal
            valid = [c for c in candles if _validate_candle(c)]
            if len(valid) < limit:
                raise Exception(
                    f"GeckoTerminal 5m: only {len(valid)} valid candles, need {limit}"
                )
            logger.info("OHLCV 5m: got %d candles from GeckoTerminal", len(valid))
            return valid[-limit:]
        except Exception as e:
            logger.warning("GeckoTerminal 5m failed: %s — fallback to DexScreener", e)

        # Fallback 2: DexScreener
        if self.dexscreener_pair_path:
            try:
                candles = await fetch_dexscreener(
                    self.session, self.dexscreener_pair_path, "5m"
                )
                valid = [c for c in candles if _validate_candle(c)]
                if len(valid) < limit:
                    raise Exception(
                        f"DexScreener 5m: only {len(valid)} valid candles, need {limit}"
                    )
                logger.info("OHLCV 5m: got %d candles from DexScreener", len(valid))
                return valid[-limit:]
            except Exception as e:
                logger.warning("DexScreener 5m failed: %s", e)

        raise Exception(
            f"All OHLCV sources failed for 5m candles (need {limit} valid candles). "
            "Tried: Binance → GeckoTerminal → DexScreener"
        )

    async def get(self, timeframe: Timeframe, limit: int = 200) -> List[Candle]:
        if self.provider == "binance":
            try:
                return await fetch_binance(self.session, timeframe, limit)
            except Exception as e:
                logger.warning("Binance failed: %s — fallback ke GeckoTerminal", e)
                try:
                    return await fetch_geckoterminal(self.session, self.pool_address, timeframe, limit)
                except Exception:
                    if self.dexscreener_pair_path:
                        return await fetch_dexscreener(self.session, self.dexscreener_pair_path, timeframe)
                    raise
        if self.provider == "geckoterminal":
            try:
                return await fetch_geckoterminal(self.session, self.pool_address, timeframe, limit)
            except Exception as e:
                logger.warning("GeckoTerminal failed: %s", e)
                if self.dexscreener_pair_path:
                    return await fetch_dexscreener(self.session, self.dexscreener_pair_path, timeframe)
                raise
        return await fetch_dexscreener(self.session, self.dexscreener_pair_path, timeframe)


async def fetch_ohlcv(
    session: aiohttp.ClientSession,
    pool: str,
    provider: Literal["geckoterminal", "dexscreener", "binance"],
    tf: Timeframe,
    dex_path: str = "",
) -> List[Candle]:
    client = OHLCVClient(session, pool, provider, dex_path)
    return await client.get(tf)
