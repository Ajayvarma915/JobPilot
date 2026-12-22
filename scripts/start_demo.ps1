# Starts the invented JobPilot demo at http://127.0.0.1:8001, separate from your real JobPilot on port 8000.
#   Double-click "Start JobPilot Demo.bat", or run: powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1
# The demo has its own database and data folder (data\demo). It cannot read or change your real data.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root "venv\Scripts\python.exe"
$Host.UI.RawUI.WindowTitle = "JobPilot DEMO (close this window to stop it)"
$demo = Join-Path $root "data\demo"
$env:JOBPILOT_DATABASE_PATH = Join-Path $demo "jobpilot_demo.db"
$env:JOBPILOT_USER_DATA_DIR = Join-Path $demo "user_data"
$env:JOBPILOT_DEMO = "1"
& $python -m scripts.seed_demo
Start-Job -ScriptBlock {
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        try { if ((Invoke-RestMethod "http://127.0.0.1:8001/api/health" -TimeoutSec 2).status -eq "ok") { Start-Process "http://127.0.0.1:8001"; break } } catch { }
    }
} | Out-Null
Write-Host "JobPilot DEMO at http://127.0.0.1:8001 (invented data). Leave this window open." -ForegroundColor Yellow
& $python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8001
