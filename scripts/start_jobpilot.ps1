# Starts JobPilot as one program and opens it in your browser: http://127.0.0.1:8000
#
#   Double-click "Start JobPilot.bat" in the project folder, or run:
#   powershell -ExecutionPolicy Bypass -File scripts\start_jobpilot.ps1
#
# The first start (and any start after the screens changed) builds the web page, which takes about a
# minute. Close this window to stop JobPilot. If it is already running, this only opens the browser.
#
# -Background is used by the start-at-sign-in task (scripts\register_autostart.ps1): no browser is opened, nothing
# waits for a key press, and the server's messages go to data\jobpilot_server.log instead of a window.
param([switch]$Background)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$address = "http://127.0.0.1:8000"
$python = Join-Path $root "venv\Scripts\python.exe"
$Host.UI.RawUI.WindowTitle = "JobPilot (close this window to stop it)"

function Test-JobPilotRunning {
    try {
        $answer = Invoke-RestMethod -Uri "$address/api/health" -TimeoutSec 3
        return ($answer.status -eq "ok")
    } catch { return $false }
}

# The optional local AI: start Ollama if it is installed and not already answering. The app works without it.
function Start-LocalAI {
    $ollama = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (-not (Test-Path $ollama)) { return }
    try { Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null }
    catch { Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden }
}
Start-LocalAI

if (Test-JobPilotRunning) {
    Write-Host "JobPilot is already running."
    if (-not $Background) { Start-Process $address }
    return
}
if (-not (Test-Path $python)) {
    Write-Host "Could not find $python. Create the virtual environment first (see docs\INSTALLATION.md)." -ForegroundColor Red
    if (-not $Background) { Read-Host "Press Enter to close" }
    return
}

# Build the web page when it is missing or older than the source.
$frontend = Join-Path $root "frontend"
$built = Join-Path $frontend "dist\index.html"
$newest = Get-ChildItem (Join-Path $frontend "src"), (Join-Path $frontend "index.html") -Recurse -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ((-not (Test-Path $built)) -or ($newest -and $newest.LastWriteTime -gt (Get-Item $built).LastWriteTime)) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Host "Node.js (npm) is needed once to build the web page. Install it from https://nodejs.org and start again." -ForegroundColor Red
        if (-not $Background) { Read-Host "Press Enter to close" }
        return
    }
    Write-Host "Building the web page (about a minute)..."
    Push-Location $frontend
    if (-not (Test-Path "node_modules")) { npm install }
    npm run build
    $buildExit = $LASTEXITCODE
    Pop-Location
    if ($buildExit -ne 0) {
        Write-Host "The web page could not be built. See the messages above." -ForegroundColor Red
        if (-not $Background) { Read-Host "Press Enter to close" }
        return
    }
}

if ($Background) {
    # Hidden and detached from any window, so closing a window can never stop it (or an update it is running).
    $logs = Join-Path $root "data"
    New-Item -ItemType Directory -Force $logs | Out-Null
    Start-Process -FilePath $python -ArgumentList "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", "8000" `
        -WorkingDirectory $root -WindowStyle Hidden -Wait `
        -RedirectStandardOutput (Join-Path $logs "jobpilot_server.log") -RedirectStandardError (Join-Path $logs "jobpilot_server_errors.log")
    return
}

# Open the browser as soon as the app answers.
Start-Job -ScriptBlock {
    param($address)
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        try {
            $answer = Invoke-RestMethod -Uri "$address/api/health" -TimeoutSec 2
            if ($answer.status -eq "ok") { Start-Process $address; break }
        } catch { }
    }
} -ArgumentList $address | Out-Null

Write-Host "Starting JobPilot at $address. Leave this window open while you use it." -ForegroundColor Green
& $python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
