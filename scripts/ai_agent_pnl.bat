@echo off
REM ═══════════════════════════════════════════════════════════════
REM  Cek Paper Trading P&L dari AI Agent
REM ═══════════════════════════════════════════════════════════════

cd /d "%~dp0"
call .venv\Scripts\activate.bat

python -c "import json; from pathlib import Path; s=json.loads(Path('logs/ai_agent_paper_state.json').read_text()); print(); print('='*50); print('  AI Agent Paper Trading P/L'); print('='*50); print(f'  ETH: {s[\"eth_balance\"]:.6f}'); print(f'  USDC: ${s[\"usdc_balance\"]:.2f}'); print(f'  Trades: {s[\"total_trades\"]} (buy:{s[\"total_buys\"]}, sell:{s[\"total_sells\"]})'); print(f'  Fees: ${s[\"total_fees_usd\"]:.4f}'); print(f'  Max DD: {s[\"max_drawdown_pct\"]:.2f}%%'); print('='*50)"

pause
