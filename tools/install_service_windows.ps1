# Start Astro Session Downloader at login on Windows (a scheduled task for the current user).
# For running from source; the Windows installer does this itself.
#
#   powershell -ExecutionPolicy Bypass -File tools\install_service_windows.ps1           install and start
#   powershell -ExecutionPolicy Bypass -File tools\install_service_windows.ps1 -Remove   stop and remove
param([switch]$Remove, [string]$Python = "")
$ErrorActionPreference = "Stop"
$Name = "Astro Session Downloader"
$Here = Split-Path -Parent $PSScriptRoot

if ($Remove) {
    Stop-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed. Your settings and downloaded frames are kept."
    exit 0
}

if (-not $Python) { $Python = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source }
if (-not $Python) { throw "Python 3.11 or later not found. Install it from python.org, or pass -Python <path to pythonw.exe>." }

$Action = New-ScheduledTaskAction -Execute $Python -Argument "-m asd serve" -WorkingDirectory $Here
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# Laptops: keep running on battery; restart if it stops.
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $Name -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Start-ScheduledTask -TaskName $Name
Write-Host "Running. Settings page: http://localhost:8090"
