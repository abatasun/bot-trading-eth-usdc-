"""Dashboard terminal real-time (Rich)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, List

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table


@dataclass
class DashboardState:
    mode: str = "paper"
    price: float = 0.0
    gas_gwei: float | None = None
    equity_usd: float = 0.0
    eth_bal: float = 0.0
    usdc_bal: float = 0.0
    open_positions: int = 0
    last_signal: str = ""
    last_error: str = ""
    ws_blocks: int = 0
    extra_rows: List[str] = field(default_factory=list)


def _render(state: DashboardState) -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="main", ratio=1),
        Layout(name="footer", size=8),
    )
    header = Panel(
        f"[bold]ETH/USDC Base Bot[/] | mode={state.mode} | price={state.price:.4f} | "
        f"gas={state.gas_gwei or 0:.4f} gwei | equity=${state.equity_usd:,.2f}",
        title="Live",
    )
    layout["header"].update(header)

    t = Table(show_header=True, header_style="bold")
    t.add_column("Metric")
    t.add_column("Value")
    t.add_row("ETH", f"{state.eth_bal:.6f}")
    t.add_row("USDC", f"{state.usdc_bal:.2f}")
    t.add_row("Open trades", str(state.open_positions))
    t.add_row("WS blocks (session)", str(state.ws_blocks))
    t.add_row("Last signal", state.last_signal[:120])
    for r in state.extra_rows[-8:]:
        t.add_row("·", r[:120])
    layout["main"].update(Panel(t, title="Account"))

    foot = state.last_error or "OK"
    layout["footer"].update(Panel(foot[:500], title="Errors / notes", border_style="red" if state.last_error else "green"))
    return layout


async def run_dashboard(state: DashboardState, refresh_sec: float) -> None:
    console = Console()
    with Live(_render(state), console=console, refresh_per_second=1 / max(refresh_sec, 0.5)) as live:
        while True:
            live.update(_render(state))
            await asyncio.sleep(refresh_sec)
