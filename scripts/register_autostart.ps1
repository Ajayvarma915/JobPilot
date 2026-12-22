# Makes JobPilot start by itself, hidden, every time you sign in to Windows, so it is always there at
# http://127.0.0.1:8000 and the scheduled daily update never depends on a window you might close.
# You run this yourself, once:
#
#   powershell -ExecutionPolicy Bypass -File scripts\register_autostart.ps1            # turn it on
#   powershell -ExecutionPolicy Bypass -File scripts\register_autostart.ps1 -Remove    # undo
#
# The task runs as you, only while you are signed in, and shows in Task Scheduler. Its messages go to
# data\jobpilot_server.log. To stop JobPilot for now:  Stop-ScheduledTask -TaskName "JobPilot start at sign-in"
# Double-clicking "Start JobPilot.bat" while it runs just opens the browser.
param([switch]$Remove)
$name = "JobPilot start at sign-in"
if ($Remove) {
    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    "Removed the scheduled task '$name'."
    return
}
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "scripts\start_jobpilot.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`" -Background" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
# Runs on battery, never stopped for taking too long, one copy only, and tried again (3 times) if it stops.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description "Starts JobPilot in the background when you sign in." -Force | Out-Null
"JobPilot will now start by itself when you sign in. Start it right now with:  Start-ScheduledTask -TaskName '$name'"
