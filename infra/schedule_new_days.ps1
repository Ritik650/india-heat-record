<#
.SYNOPSIS
Registers a daily Windows task that runs infra/new_days.sh in WSL, which loads NOAA's new days for Indian stations.

.DESCRIPTION
WSL does not run cron by itself, so on Windows the daily load runs from Task Scheduler. By default the task starts at
the local time that matches 02:30 UTC, an hour and a half after NCEI posts the night's station files.

The task runs as you, while you are logged on, because WSL needs your session. It runs late if the computer was off at
the set time, runs on battery, skips a start while the previous run is still going, and is stopped after two hours.
new_days.sh starts ClickHouse if it is not running and stops it afterwards. The log is ~/heat/log/new_days.log in WSL,
and every run is also a row in heat.india_raw_loads.

.PARAMETER Distro
The WSL distribution that holds ClickHouse. Empty means the default distribution.

.PARAMETER At
Local start time, such as 08:00. Empty means the local time of 02:30 UTC.

.PARAMETER Remove
Remove the task instead.

.PARAMETER Show
Print the command the task would run, and register nothing.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File infra\schedule_new_days.ps1 -Distro Ubuntu-20.04

.EXAMPLE
powershell -ExecutionPolicy Bypass -File infra\schedule_new_days.ps1 -Remove
#>
param(
    [string]$Distro = "",
    [string]$At = "",
    [switch]$Remove,
    [switch]$Show
)
$ErrorActionPreference = "Stop"
$TaskName = "india-heat-record new days"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed the task '$TaskName'."
    return
}

$distroArgs = @()
if ($Distro) { $distroArgs = @("-d", $Distro) }

# The script's path as WSL sees it, such as /mnt/c/.../infra/new_days.sh.
$windowsPath = (Join-Path $PSScriptRoot "new_days.sh") -replace "\\", "/"
$wslPath = (& wsl.exe @distroArgs -e wslpath -a $windowsPath | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $wslPath.StartsWith("/")) {
    throw "WSL could not translate $windowsPath (got '$wslPath'). Is the distribution installed?"
}
if ($wslPath.Contains("'")) {
    throw "The path $wslPath contains a single quote; move the repository to a path without one."
}

$command = "mkdir -p ~/heat/log && bash '$wslPath' >> ~/heat/log/new_days.log 2>&1"
$argument = "-e bash -c `"$command`""
if ($Distro) { $argument = "-d $Distro $argument" }

if ($At) {
    $start = [datetime]::ParseExact($At, "HH:mm", [Globalization.CultureInfo]::InvariantCulture)
} else {
    $utc = [datetime]::SpecifyKind([datetime]::UtcNow.Date.AddHours(2.5), [DateTimeKind]::Utc)
    $start = $utc.ToLocalTime()
}

if ($Show) {
    Write-Output "Daily at $($start.ToString('HH:mm')) local time:"
    Write-Output "wsl.exe $argument"
    return
}

$action = New-ScheduledTaskAction -Execute "wsl.exe" -Argument $argument
$trigger = New-ScheduledTaskTrigger -Daily -At $start
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Loads NOAA's new days for Indian stations into ClickHouse (india-heat-record, infra/new_days.sh)." `
    -Force | Out-Null
Write-Output "Registered '$TaskName': daily at $($start.ToString('HH:mm')) local time, running wsl.exe $argument"
Write-Output "Remove it with: powershell -ExecutionPolicy Bypass -File infra\schedule_new_days.ps1 -Remove"
