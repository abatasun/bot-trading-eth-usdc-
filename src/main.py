"""Entry point: loop trading async + opsional dashboard & WS heartbeat."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from typing import Any, Dict

import aiohttp

from src.config import Settings, TradingMode, load_settings
from src.dashboard.terminal import DashboardState, run_dashboard
from src.data.ohlcv import OHLCVClient
from src.execution.paper_broker import PaperBroker
from src.execution.uniswap_v3 import UniswapV3Executor
from src.execution.web3_client import Web3Stack
from src.infra.csv_logger import CsvEventLogger, CsvTradeLogger
from src.infra.reconnecting_ws import reconnecting_ws_loop
from src.infra.telegram import TelegramNotifier
from src.risk.manager import RiskManager
from src.strategy import make_strategy

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("bot")


async def _ws_task(settings: Settings, dash: DashboardState) -> None:
    async def on_msg(msg: Dict[str, Any]) -> None:
        if msg.get("method") == "eth_subscription":
            dash.ws_blocks += 1

    await reconnecting_ws_loop(settings.rpc_wss_url, on_msg, subscribe_new_heads=True)


async def trading_loop(
    settings: Settings,
    session: aiohttp.ClientSession,
    dash: DashboardState,
    tg: TelegramNotifier,
) -> None:
    logger.info(
        "Loop trading dimulai | mode=%s | poll=%ss",
        settings.trading_mode.value,
        45.0,
    )
    print(
        f"[bot] Loop jalan — mode={settings.trading_mode.value} — Ctrl+C untuk berhenti",
        flush=True,
    )
    data = OHLCVClient(
        session,
        settings.pool_address,
        settings.ohlcv_provider,
        settings.dexscreener_pair_url,
    )
    strat = make_strategy(settings)
    risk = RiskManager(settings)
    events = CsvEventLogger(settings.event_log_file)
    trades = CsvTradeLogger(settings.trade_history_file)
    web3_stack = Web3Stack(settings)
    paper: PaperBroker | None = None
    executor: UniswapV3Executor | None = None

    if settings.trading_mode == TradingMode.PAPER:
        paper = PaperBroker(settings, 0.0, settings.account_equity_usd)
    else:
        if not settings.private_key or not web3_stack.account:
            raise RuntimeError("LIVE mode memerlukan PRIVATE_KEY di .env")
        ok = await web3_stack.chain_ok()
        if not ok:
            await tg.error(session, "RPC chain id bukan Base (8453)")
            raise RuntimeError("Invalid chain")
        executor = UniswapV3Executor(web3_stack.w3, settings, web3_stack.account)

    poll_sec = 45.0

    while True:
        try:
            c1 = await data.get("1h", limit=220)
            c4 = await data.get("4h", limit=220)
            c15 = await data.get("15m", limit=220)
            if not c1:
                raise RuntimeError("OHLCV 1H kosong")
            mark = float(c1[-1].close)
            gas_gwei = await web3_stack.gas_gwei()

            snap = await web3_stack.snapshot(mark)
            if paper:
                dash.eth_bal = paper.state.eth
                dash.usdc_bal = paper.state.usdc
                dash.equity_usd = paper.equity_usd(mark)
            else:
                dash.eth_bal = snap.eth_balance
                dash.usdc_bal = snap.usdc_balance
                dash.equity_usd = snap.equity_usd

            dash.mode = settings.trading_mode.value
            dash.price = mark
            dash.gas_gwei = gas_gwei
            dash.open_positions = len(risk.open_positions)

            # Coba dulu dengan candles_15m untuk strategi yang mendukungnya
            try:
                sig = strat.evaluate(c1, c4, gas_gwei=gas_gwei, candles_15m=c15)
            except TypeError:
                sig = strat.evaluate(c1, c4, gas_gwei=gas_gwei)
            dash.last_signal = sig.reason or ("buy" if sig.should_buy else "sell" if sig.should_sell else "hold")

            logger.info(
                "tick | harga=%.4f gas_gwei=%s | sinyal=%s | rsi=%s | divergence=%s",
                mark,
                f"{gas_gwei:.4f}" if gas_gwei is not None else "n/a",
                dash.last_signal[:80] if dash.last_signal else "-",
                f"{sig.meta.get('rsi'):.2f}" if sig.meta.get("rsi") is not None else "n/a",
                sig.meta.get("rsi_divergence", False),
            )

            risk.update_trailing(mark)

            # Keluar TP/SL/trailing
            for p in risk.check_exits(mark):
                pnl = p.size_eth * (mark - p.entry_price)
                trades.trade("SELL", p, mark, pnl_usd=pnl, reason="tp_sl_trail")
                events.log("INFO", "SELL", f"{p.id} pnl={pnl:.2f}")
                await tg.sell(session, f"{p.id} @ {mark:.4f} pnl=${pnl:.2f}")
                await tg.pnl(session, f"Closed {p.id}: ${pnl:.2f}")
                if pnl < 0:
                    risk.register_loss()
                else:
                    risk.register_win()

                if settings.trading_mode == TradingMode.PAPER and paper:
                    paper.apply_sell_eth(p.size_eth, mark, settings.slippage_bps)
                elif executor:
                    try:
                        await executor.swap_eth_to_usdc(p.size_eth, mark)
                    except Exception as e:
                        await tg.error(session, f"Sell swap failed: {e}")
                        events.log("ERROR", "sell_swap", str(e))

            # Death cross / sinyal jual strategi
            if sig.should_sell and risk.open_positions:
                for p in risk.close_on_signal(mark):
                    pnl = p.size_eth * (mark - p.entry_price)
                    trades.trade("SELL", p, mark, pnl_usd=pnl, reason=sig.reason)
                    events.log("INFO", "SELL", sig.reason)
                    await tg.sell(session, f"{sig.reason} {p.id} @ {mark:.4f}")
                    await tg.pnl(session, f"Closed {p.id}: ${pnl:.2f}")
                    if pnl < 0:
                        risk.register_loss()
                    else:
                        risk.register_win()
                    if settings.trading_mode == TradingMode.PAPER and paper:
                        paper.apply_sell_eth(p.size_eth, mark, settings.slippage_bps)
                    elif executor:
                        try:
                            await executor.swap_eth_to_usdc(p.size_eth, mark)
                        except Exception as e:
                            await tg.error(session, f"Sell swap failed: {e}")

            # Entry
            if sig.should_buy and risk.can_open() and not risk.in_cooldown():
                eq = dash.equity_usd
                size_eth = risk.size_eth_for_risk(eq, mark)
                usdc_need = size_eth * mark
                if settings.trading_mode == TradingMode.PAPER and paper:
                    if paper.state.usdc < usdc_need:
                        events.log("WARN", "skip_buy", "USDC paper tidak cukup")
                    else:
                        filled = paper.apply_buy_eth(usdc_need, mark, settings.slippage_bps)
                        if filled > 0:
                            p = risk.open_long(mark, filled)
                            trades.trade("BUY", p, mark, reason=sig.reason, extra=sig.meta)
                            events.log("INFO", "BUY", sig.reason)
                            await tg.buy(session, f"{sig.reason} size={filled:.4f} ETH @ {mark:.4f}")
                elif executor and web3_stack.account:
                    if snap.usdc_balance < usdc_need * 1.01:
                        events.log("WARN", "skip_buy", "USDC on-chain tidak cukup")
                    else:
                        try:
                            eth_before = snap.eth_balance
                            await executor.swap_usdc_to_eth(usdc_need, mark)
                            # Patch 2026-06-24: open the risk position on the ETH
                            # actually received from the swap, not the paper-
                            # intended size_eth. We measure the realized ETH by
                            # taking a fresh snapshot and comparing eth_balance.
                            # The delta (≈ bought gas-adjusted) avoids the
                            # inflated-size bug where exits/PnL were computed on
                            # an unrealized notional.
                            try:
                                snap_after = await web3_stack.snapshot(mark)
                                filled_eth = snap_after.eth_balance - eth_before
                            except Exception as meas_e:
                                logger.warning(
                                    "could not re-measure ETH after swap (%s) "
                                    "— falling back to intended size", meas_e,
                                )
                                filled_eth = size_eth
                            if filled_eth <= 0:
                                filled_eth = size_eth
                            p = risk.open_long(mark, filled_eth)
                            trades.trade("BUY", p, mark, reason=sig.reason, extra=sig.meta)
                            await tg.buy(session, f"LIVE {sig.reason} size={filled_eth:.4f} ETH spend ~${usdc_need:.2f}")
                        except Exception as e:
                            dash.last_error = str(e)
                            events.log("ERROR", "buy_swap", str(e))
                            await tg.error(session, f"Buy swap failed: {e}")

            dash.last_error = ""
        except Exception as e:
            dash.last_error = str(e)
            logger.exception("loop error")
            events.log("ERROR", "loop", str(e))
            await tg.error(session, str(e))

        await asyncio.sleep(poll_sec)


async def _amain() -> None:
    parser = argparse.ArgumentParser(description="ETH/USDC Base bot")
    parser.add_argument("--dashboard", action="store_true", help="Tampilkan dashboard Rich")
    parser.add_argument("--no-ws", action="store_true", help="Matikan WebSocket heartbeat")
    args = parser.parse_args()
    settings = load_settings()
    settings.log_dir.mkdir(parents=True, exist_ok=True)

    dash = DashboardState()
    tg = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id)
    async with aiohttp.ClientSession() as session:
        tasks = [asyncio.create_task(trading_loop(settings, session, dash, tg))]
        if not args.no_ws:
            tasks.append(asyncio.create_task(_ws_task(settings, dash)))
        if args.dashboard:
            tasks.append(asyncio.create_task(run_dashboard(dash, settings.dashboard_refresh_sec)))
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for i, res in enumerate(results):
            if isinstance(res, Exception):
                logger.error("Task #%s berhenti dengan error: %s", i, res, exc_info=res)
        print(
            "[bot] Peringatan: proses utama selesai tanpa Ctrl+C (biasanya tidak terjadi).",
            flush=True,
        )


def main() -> None:
    print("[bot] Memuat konfigurasi & menjalankan asyncio…", flush=True)
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        print("\n[bot] Dihentikan (Ctrl+C).", flush=True)
        sys.exit(0)


if __name__ == "__main__":
    main()