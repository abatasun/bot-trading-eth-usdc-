"""Market analysis: pull all available data and summarize current conditions."""
import sys
sys.path.insert(0, ".")
import asyncio
import aiohttp
import numpy as np
from src.config import load_settings
from src.data.ohlcv import OHLCVClient, fetch_binance_btc
from src.data.onchain_context import OnchainAggregator
from src.indicators.technical import ema, rsi, atr, bollinger, adx
from src.ml_scalper.onchain_signals import OnchainSignals
from web3 import AsyncWeb3


async def main():
    s = load_settings()

    async with aiohttp.ClientSession() as session:
        client = OHLCVClient(session, s.pool_address, s.ohlcv_provider, s.dexscreener_pair_url)

        # Fetch ETH candles
        c1h = await client.get("1h", limit=200)
        c4h = await client.get("4h", limit=200)
        btc_4h = await fetch_binance_btc(session, "4h", limit=200)

    if not c1h or not c4h:
        print("Failed to fetch candles")
        return

    # Current price
    price = c1h[-1].close
    print("=" * 65)
    print(f"  MARKET ANALYSIS — ETH ${price:.2f}")
    print("=" * 65)

    # --- Technical Indicators (1H) ---
    closes_1h = np.array([c.close for c in c1h], dtype=float)
    highs_1h = np.array([c.high for c in c1h], dtype=float)
    lows_1h = np.array([c.low for c in c1h], dtype=float)

    rsi_1h = rsi(closes_1h, 14)
    ema20 = ema(closes_1h, 20)
    ema50 = ema(closes_1h, 50)
    ema200 = ema(closes_1h, 200)
    atr_1h = atr(highs_1h, lows_1h, closes_1h, 14)
    bb_lo, bb_mid, bb_up = bollinger(closes_1h, 20, 2.0)

    print(f"\n  TECHNICAL (1H)")
    print(f"  RSI(14):    {rsi_1h[-1]:.1f}")
    print(f"  EMA20:      ${ema20[-1]:.2f} ({(price/ema20[-1]-1)*100:+.2f}%)")
    print(f"  EMA50:      ${ema50[-1]:.2f} ({(price/ema50[-1]-1)*100:+.2f}%)")
    print(f"  EMA200:     ${ema200[-1]:.2f} ({(price/ema200[-1]-1)*100:+.2f}%)")
    print(f"  ATR(14):    ${atr_1h[-1]:.2f} ({atr_1h[-1]/price*100:.2f}%)")
    print(f"  BB Upper:   ${bb_up[-1]:.2f}")
    print(f"  BB Lower:   ${bb_lo[-1]:.2f}")
    bb_pos = (price - bb_lo[-1]) / (bb_up[-1] - bb_lo[-1]) * 100
    print(f"  BB Position: {bb_pos:.0f}% (0=lower, 100=upper)")

    # Trend
    trend_1h = "BULLISH" if ema20[-1] > ema50[-1] > ema200[-1] else \
               "BEARISH" if ema20[-1] < ema50[-1] < ema200[-1] else "MIXED"
    print(f"  Trend 1H:   {trend_1h}")

    # --- Technical Indicators (4H) ---
    closes_4h = np.array([c.close for c in c4h], dtype=float)
    highs_4h = np.array([c.high for c in c4h], dtype=float)
    lows_4h = np.array([c.low for c in c4h], dtype=float)

    rsi_4h = rsi(closes_4h, 14)
    ema100_4h = ema(closes_4h, 100)
    ema200_4h = ema(closes_4h, 200)
    adx_4h = adx(highs_4h, lows_4h, closes_4h, 14)

    print(f"\n  TECHNICAL (4H)")
    print(f"  RSI(14):    {rsi_4h[-1]:.1f}")
    print(f"  EMA100:     ${ema100_4h[-1]:.2f}")
    print(f"  EMA200:     ${ema200_4h[-1]:.2f}")
    trend_4h = "BULLISH" if ema100_4h[-1] > ema200_4h[-1] else "BEARISH"
    print(f"  Trend 4H:   {trend_4h} (EMA100 {'>' if ema100_4h[-1] > ema200_4h[-1] else '<'} EMA200)")
    if not np.isnan(adx_4h[-1]):
        print(f"  ADX(14):    {adx_4h[-1]:.1f} ({'trending' if adx_4h[-1] > 25 else 'ranging'})")

    # --- BTC ---
    if btc_4h:
        btc_closes = np.array([c.close for c in btc_4h], dtype=float)
        btc_rsi = rsi(btc_closes, 14)
        btc_price = btc_closes[-1]
        print(f"\n  BTC")
        print(f"  Price:      ${btc_price:,.0f}")
        print(f"  RSI(14) 4H: {btc_rsi[-1]:.1f}")
        btc_ema50 = ema(btc_closes, 50)
        print(f"  vs EMA50:   {(btc_price/btc_ema50[-1]-1)*100:+.2f}%")

    # --- Derivatives (Binance Futures) ---
    try:
        deriv = OnchainSignals()
        ctx = await deriv.fetch()
        if ctx.fetch_ok:
            print(f"\n  DERIVATIVES (Binance Futures)")
            print(f"  Funding Rate:     {ctx.funding_rate*100:.4f}% ({ctx.funding_rate_annualized:.1f}% ann.)")
            print(f"  Funding Sentiment:{ctx.funding_sentiment:+.2f} (-1=short, +1=long)")
            print(f"  Open Interest:    ${ctx.open_interest_usd/1e9:.2f}B")
            print(f"  OI Change 1H:     {ctx.oi_change_1h_pct:+.2f}%")
            print(f"  OI Change 4H:     {ctx.oi_change_4h_pct:+.2f}%")
            print(f"  L/S Ratio:        {ctx.long_short_ratio:.3f}")
            print(f"  Taker Buy Ratio:  {ctx.taker_buy_ratio:.3f} (>0.5=buyers)")
            print(f"  Taker Imbalance:  {ctx.taker_imbalance:+.3f}")
            print(f"  Leverage Sent.:   {ctx.leverage_sentiment:+.2f}")
            print(f"  Contrarian:       {ctx.contrarian_signal:+.2f}")
    except Exception as e:
        print(f"\n  DERIVATIVES: failed ({e})")

    # --- On-Chain (Base) ---
    try:
        w3 = AsyncWeb3(AsyncWeb3.AsyncHTTPProvider(s.rpc_http_url))
        agg = OnchainAggregator(w3, s.pool_address, whale_lookback_blocks=50, liq_lookback_blocks=50)
        oc = await agg.fetch(reference_price=price)
        print(f"\n  ON-CHAIN (Base Pool)")
        print(f"  On-chain Price:   ${oc.price.eth_price_usd:.2f} (dev: {oc.price.deviation_pct:+.3f}%)")
        print(f"  Whale Sentiment:  {oc.whale.whale_sentiment:+.2f}")
        print(f"  Whale Transfers:  {oc.whale.whale_transfers_count}")
        print(f"  Liquidity Score:  {oc.liquidity.liquidity_score:.2f} ({oc.liquidity.liquidity_trend})")
        print(f"  Execution Safe:   {oc.execution_safe}")
        print(f"  Bullish Score:    {oc.onchain_bullish_score:+.2f}")
    except Exception as e:
        print(f"\n  ON-CHAIN: failed ({e})")

    # --- Summary ---
    print(f"\n{'=' * 65}")
    print(f"  KESIMPULAN")
    print(f"{'=' * 65}")

    signals = []
    if rsi_1h[-1] < 30: signals.append("RSI 1H OVERSOLD")
    elif rsi_1h[-1] > 70: signals.append("RSI 1H OVERBOUGHT")
    if rsi_4h[-1] < 30: signals.append("RSI 4H OVERSOLD")
    elif rsi_4h[-1] > 70: signals.append("RSI 4H OVERBOUGHT")
    if price < bb_lo[-1]: signals.append("BELOW BB LOWER")
    if price > bb_up[-1]: signals.append("ABOVE BB UPPER")
    if trend_4h == "BEARISH": signals.append("4H BEARISH TREND")
    if trend_4h == "BULLISH": signals.append("4H BULLISH TREND")

    if not signals:
        signals.append("NEUTRAL / NO EXTREME")

    for sig in signals:
        print(f"  • {sig}")

    # Bot action recommendation
    print(f"\n  Bot Status:")
    if rsi_1h[-1] <= 28:
        print(f"  → SWING BUY bisa trigger (RSI {rsi_1h[-1]:.0f} <= 28)")
    elif rsi_1h[-1] >= 75:
        print(f"  → SWING SELL bisa trigger (RSI {rsi_1h[-1]:.0f} >= 75)")
    else:
        print(f"  → HOLD (RSI {rsi_1h[-1]:.0f} — tidak di extreme)")

    print()


if __name__ == "__main__":
    asyncio.run(main())
