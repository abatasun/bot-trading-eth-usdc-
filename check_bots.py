"""Bot Dashboard - Compare 3 Bots"""
import json, urllib.request

def binance_prices():
    url = "https://api.binance.com/api/v3/ticker/price"
    with urllib.request.urlopen(url, timeout=30) as r:
        return {x["symbol"]: float(x["price"]) for x in json.load(r)}

def get_swing(p):
    try:
        with open("logs/swing_state.json") as f:
            d = json.load(f)
        pp = d["paper_portfolio"]
        eth, usdc = pp.get("eth", 0), pp.get("usdc", 0)
        price = p.get("ETHUSDT", 0)
        eq = eth * price + usdc
        start = pp.get("start_eth", 0) * price + pp.get("start_usdc", 6300)
        roi = (eq / start - 1) * 100 if start > 0 else 0
        peak = d.get("policy_state", {}).get("equity_peak_usd", start)
        dd = (peak - eq) / peak * 100 if peak > 0 else 0
        return eq, roi, dd
    except Exception:
        return None, 0, 0

def get_ar(p):
    try:
        with open("logs/asset_rotation_state.json") as f:
            d = json.load(f)
        cash = d.get("cash_usd", 6000)
        holdings = d.get("holdings", {})
        mapping = {"ETH": "ETHUSDT", "BTC": "BTCUSDT", "SOL": "SOLUSDT",
                   "XRP": "XRPUSDT", "DOGE": "DOGEUSDT", "XLM": "XLMUSDT",
                   "AVAX": "AVAXUSDT", "NEAR": "NEARUSDT", "SUI": "SUIUSDT",
                   "LTC": "LTCUSDT", "TRX": "TRXUSDT"}
        hval = 0
        for sym, qty in holdings.items():
            pair = mapping.get(sym, sym + "USDT")
            hval += qty * p.get(pair, 0)
        eq = cash + hval
        roi = (eq / 6000 - 1) * 100
        peak = d.get("equity_peak_usd", 6000)
        dd = (peak - eq) / peak * 100 if peak > 0 else 0
        return eq, roi, dd
    except Exception:
        return None, 0, 0

def get_bh(p):
    try:
        with open("logs/breakout_hunter_state.json") as f:
            d = json.load(f)
        eth = d.get("paper_eth", 0)
        usdc = d.get("paper_usdc", 0)
        price = p.get("ETHUSDT", 0)
        eq = eth * price + usdc
        roi = (eq / 6000 - 1) * 100
        peak = d.get("equity_peak_usd", 6000)
        dd = (peak - eq) / peak * 100 if peak > 0 else 0
        return eq, roi, dd
    except Exception:
        return None, 0, 0

prices = binance_prices()
eth_price = prices.get("ETHUSDT", 0)
sep = "=" * 60

print("\n" + sep)
print("  BOT COMPARISON DASHBOARD")
print("  ETH Price: $" + f"{eth_price:,.2f}")
print(sep)

bots = []
for name, getter in [("Swing Accumulator", get_swing), ("Asset Rotation", get_ar), ("Breakout Hunter", get_bh)]:
    eq, roi, dd = getter(prices)
    if eq is None:
        print("\n  " + name + ": state not found / error")
        continue
    bots.append((name, eq, roi, dd))
    print("\n  " + name)
    print("    Equity:  $" + f"{eq:>12,.2f}")
    print("    ROI:     " + f"{roi:>+11.2f}" + "%")
    print("    Max DD:  " + f"{dd:>11.2f}" + "%")

if len(bots) > 1:
    print("\n" + sep)
    print("  RANKING BY ROI:")
    for rank, (name, eq, roi, dd) in enumerate(sorted(bots, key=lambda x: -x[2]), 1):
        line = f"    #{rank} {name:20s}  ROI: {roi:>+7.2f}%  |  EQ: ${eq:>10,.2f}"
        print(line)
    print(sep + "\n")
else:
    print("\n" + sep + "\n")
