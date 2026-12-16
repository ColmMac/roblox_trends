<#
.SYNOPSIS
  Update the tracker every 6 hours with Windows Task Scheduler, even when the dashboard is closed.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\schedule_updates.ps1
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\schedule_updates.ps1 -Remove
#>
param([switch]$Remove)

$ErrorActionPreference = 'Stop'
$name = 'Roblox Trend Tracker Update'
$root = Split-Path -Parent $PSScriptRoot

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Host "Removed the scheduled task '$name'."
    exit 0
}

# pythonw.exe has no console, so no window flashes up.
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) {
    throw "$python is missing. Start the tracker once with run.bat, then try again."
}

$action = New-ScheduledTaskAction -Execute $python -Argument '-m backend.update' -WorkingDirectory $root
# From midnight: 00:00, 06:00, 12:00 and 18:00.
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Hours 6)
# StartWhenAvailable catches up after the computer was off or asleep.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description 'Polls Roblox and stores a new snapshot for the trend tracker.' | Out-Null

$next = (Get-ScheduledTaskInfo -TaskName $name).NextRunTime
Write-Host "Scheduled '$name' every 6 hours. Next run: $next. Log: data\update.log"
