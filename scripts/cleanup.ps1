# 1. Hapus sampah
   Remove-Item '$null',"Close","sweep_results.txt","test_output.txt" -EA SilentlyContinue
   # 2. Pindah .bat ke scripts (kecuali START_BOT)
   Get-ChildItem *.bat | ?{ $_.Name -ne "START_BOT.bat" } | Move-Item scripts\ -EA SilentlyContinue
   # 3. Pindah .ps1 ke scripts
   Get-ChildItem *.ps1 | Move-Item scripts\ -EA SilentlyContinue
   # 4. Pindah utility .py ke scripts
   Move-Item _*.py,alerts_fast.py,check_bots.py,grid_backtest.py,ml_scalper_loop.py,run_ai_agent.py,test_cdp_connection.py,test_sweep_verify.py scripts\ -EA SilentlyContinue
   # 5. Hapus .env backup lama (pertahankan 1 terbaru)
   Get-ChildItem .env.bak* | Sort LastWriteTime -Descending | Select -Skip 1 | Remove-Item
   # 6. Hapus backtest txt lama di logs
   cd logs
   Get-ChildItem backtest_*.txt | Remove-Item -EA SilentlyContinue
   # 7. Hapus state detector koin tidak dipakai
   Get-ChildItem bottom_detector_state_*.json | ?{ $_.Name -notmatch "eth|btc" } | Remove-Item
   Write-Host "CLEANUP SELESAI!" -ForegroundColor Green