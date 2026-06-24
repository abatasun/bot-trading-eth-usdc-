"""Paper trading: simulate fills at spot with slippage model."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class PaperState:
    eth: float
    usdc: float


class PaperBroker:
    def __init__(self, settings: Settings, start_eth: float, start_usdc: float):
        self.s = settings
        self.state = PaperState(eth=start_eth, usdc=start_usdc)

    def equity_usd(self, price: float) -> float:
        return self.state.eth * price + self.state.usdc

    def apply_buy_eth(self, usdc_spent: float, price: float, slippage_bps: int) -> float:
        eff = price * (1 + slippage_bps / 10_000)
        if usdc_spent <= 0 or self.state.usdc < usdc_spent:
            return 0.0
        eth_out = usdc_spent / eff
        self.state.usdc -= usdc_spent
        self.state.eth += eth_out
        return eth_out

    def apply_sell_eth(self, eth_sold: float, price: float, slippage_bps: int) -> float:
        eff = price * (1 - slippage_bps / 10_000)
        if eth_sold <= 0 or self.state.eth < eth_sold:
            return 0.0
        usdc_out = eth_sold * eff
        self.state.eth -= eth_sold
        self.state.usdc += usdc_out
        return usdc_out
