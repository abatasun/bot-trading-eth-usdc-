"""Position sizing, cooldown, max open trades, SL/TP/trailing updates."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from src.config import Settings
from src.models import Position, Side, TradeStatus


@dataclass
class RiskState:
    consecutive_losses: int = 0
    cooldown_until: Optional[datetime] = None


class RiskManager:
    def __init__(self, settings: Settings):
        self.s = settings
        self.state = RiskState()
        self.open_positions: List[Position] = []

    def in_cooldown(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        if self.state.cooldown_until and now < self.state.cooldown_until:
            return True
        return False

    def register_loss(self, now: datetime | None = None) -> None:
        """Catat loss; jika cooldown trigger, mulai dari ``now`` (default: wallclock).

        Backtest harus mengirim ``now`` berbasis timestamp candle agar
        cooldown bekerja relatif terhadap waktu pasar, bukan waktu eksekusi
        proses Python.
        """
        now = now or datetime.now(timezone.utc)
        self.state.consecutive_losses += 1
        if self.state.consecutive_losses >= self.s.cooldown_after_consecutive_losses:
            self.state.cooldown_until = now + timedelta(hours=self.s.cooldown_hours)
            self.state.consecutive_losses = 0

    def register_win(self) -> None:
        self.state.consecutive_losses = 0

    def can_open(self, now: datetime | None = None) -> bool:
        if self.in_cooldown(now):
            return False
        return len(self.open_positions) < self.s.max_open_trades

    def size_eth_for_risk(self, equity_usd: float, price: float) -> float:
        """Risk 1% of equity with 1.5% stop → position notional ≈ equity * risk / sl."""
        if price <= 0:
            return 0.0
        risk_usd = equity_usd * self.s.max_risk_pct_per_trade
        notional = risk_usd / self.s.stop_loss_pct
        eth = notional / price
        return max(0.0, eth)

    def size_eth_for_stop(
        self,
        equity_usd: float,
        entry_price: float,
        stop_price: float,
    ) -> float:
        """Sizing dengan SL absolut (untuk strategi ATR-based).

        Posisi diukur agar (entry − stop) × size_eth = equity × risk_pct.
        """
        if entry_price <= 0 or stop_price >= entry_price:
            return 0.0
        risk_usd = equity_usd * self.s.max_risk_pct_per_trade
        per_eth_loss = entry_price - stop_price
        if per_eth_loss <= 0:
            return 0.0
        return max(0.0, risk_usd / per_eth_loss)

    def open_long(
        self,
        entry: float,
        size_eth: float,
        *,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> Position:
        """Buka long. SL/TP bisa di-override oleh strategi (mis. ATR-based)."""
        sl = stop_loss if stop_loss is not None else entry * (1 - self.s.stop_loss_pct)
        tp = take_profit if take_profit is not None else entry * (1 + self.s.take_profit_pct)
        p = Position(
            side=Side.BUY,
            entry_price=entry,
            size_eth=size_eth,
            size_usdc=size_eth * entry,
            stop_loss=sl,
            take_profit=tp,
            high_water=entry,
        )
        self.open_positions.append(p)
        return p

    def update_trailing(self, mark: float) -> None:
        # Toggle: matikan trailing supaya R:R nominal terealisasi.
        if not self.s.enable_trailing:
            return
        for p in self.open_positions:
            if p.status != TradeStatus.OPEN:
                continue
            if mark > p.high_water:
                p.high_water = mark
            pnl = p.unrealized_pnl_pct(mark)
            if pnl >= self.s.trailing_activate_profit_pct:
                p.trailing_active = True
            if p.trailing_active:
                trail = p.high_water * (1 - self.s.trailing_offset_pct)
                p.stop_loss = max(p.stop_loss, trail)

    def check_exits(self, mark: float) -> List[Position]:
        """Return positions that should be closed; removes them from open list."""
        to_close: List[Position] = []
        remain: List[Position] = []
        for p in self.open_positions:
            if p.status != TradeStatus.OPEN:
                continue
            hit_sl = mark <= p.stop_loss
            hit_tp = mark >= p.take_profit
            if hit_sl or hit_tp:
                p.status = TradeStatus.CLOSED
                to_close.append(p)
            else:
                remain.append(p)
        self.open_positions = remain
        return to_close

    def close_on_signal(self, mark: float) -> List[Position]:
        """Close all open longs (e.g. death cross)."""
        out = list(self.open_positions)
        for p in out:
            p.status = TradeStatus.CLOSED
        self.open_positions = []
        return out
