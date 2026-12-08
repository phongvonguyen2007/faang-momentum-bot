# Launched by Windows Task Scheduler ("Momentum Rebalance Bot") on weekdays at 6:30 AM PT.
Set-Location "C:\Users\YOUR-NAME\trading"
$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path ".\run_output.log" -Value "`n===== $stamp =====" -Encoding utf8
& "C:\Users\YOUR-NAME\.local\bin\claude.exe" -p "Run the daily routine in CLAUDE.md. Follow the DRY_RUN setting in CLAUDE.md exactly." *>> ".\run_output.log"
