@echo off
REM ═══════════════════════════════════════════════════════════════
REM  Trading Decision Agent — Advisory Mode (default)
REM  Evaluasi setiap 15 menit, kirim notifikasi Telegram,
REM  TIDAK eksekusi trade.
REM
REM  Untuk active mode (eksekusi trade):
REM    set AI_AGENT_MODE=active
REM    python run_ai_agent.py
REM
REM  Tutup dengan Ctrl+C
REM ═══════════════════════════════════════════════════════════════

cd /d "%~dp0"
call .venv\Scripts\activate.bat

set AI_AGENT_MODE=advisory
python run_ai_agent.py

pause
