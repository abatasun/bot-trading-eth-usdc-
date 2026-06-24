"""Cross-DEX Arbitrage Simulation Module.

Simulates arbitrage opportunities between multiple DEX pools (Uniswap V3,
Aerodrome, BaseSwap) on Base L2 for ETH/USDC pair.

IMPORTANT: This is a SIMULATION, not real historical arbitrage data.
Real cross-DEX arbitrage requires:
- Low-latency execution infrastructure
- Simultaneous monitoring of multiple pool contracts
- Competition with other MEV/arb bots
- Tick-level orderbook data from each pool

The simulation uses 5-minute candle data as a reference price and models
price discrepancies between pools using a stochastic model calibrated to
real-world observations on Base L2.
"""
