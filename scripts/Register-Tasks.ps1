<#
.SYNOPSIS
    Registers (or removes) the Windows scheduled tasks that run Market Intel in the background.

.DESCRIPTION
    Creates two tasks for the current user. No administrator rights are needed.

      MarketIntel-Collect   every 15 minutes:  mi collect --source <Source>
      MarketIntel-Backup    daily at 03:30:    mi backup create --db <demo|live>

    Both tasks run in the background with no window; what they print goes to a log file in the
    data folder. They run only while you are logged in, and catch up if the PC was off at the
    scheduled time. That is safe: the collector only does what is due, never runs twice at once (it takes a
    lease), and back-fills the days it missed.

    The default source is "synthetic" (the demo database, no network).

    -Source ccucheck needs written permission from the provider first.
    Until then that task would start, be refused, and exit.

    Run this yourself when you want scheduling. Nothing else in the project runs it for you.

.EXAMPLE
    .\scripts\Register-Tasks.ps1                    # schedule the synthetic demo collector
    .\scripts\Register-Tasks.ps1 -Source ccucheck   # schedule CCUCheck (after its permission)
    .\scripts\Register-Tasks.ps1 -Remove            # delete both tasks
#>
[CmdletBinding()]
param(
    [ValidateSet('synthetic', 'ccucheck')]
    [string]$Source = 'synthetic',

    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$taskNames = @('MarketIntel-Collect', 'MarketIntel-Backup')

if ($Remove) {
    foreach ($name in $taskNames) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "Removed $name"
        }
        else {
            Write-Host "$name was not registered"
        }
    }
    return
}

# Use the project's own Python (created by `py -m uv sync`), so the tasks don't depend on PATH.
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "Can't find $python. Run 'py -m uv sync' in $projectRoot first."
}
# The same Python without a console window: the tasks use it so nothing appears on screen.
$pythonw = Join-Path $projectRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) {
    throw "Can't find $pythonw. Run 'py -m uv sync' in $projectRoot first."
}

$db = if ($Source -eq 'synthetic') { 'demo' } else { 'live' }

# Ask the tool where its data lives (config/settings.toml plus .env) and keep the logs next to
# the databases, so the task and the commands you type always agree on the folder.
$dataDir = (& $python -c "from marketintel.config import load_settings; print(load_settings().data_dir)" | Select-Object -Last 1)
if (-not $dataDir) {
    throw "Could not read the data folder from the settings."
}
$dataDir = $dataDir.Trim()
$logDir = Join-Path $dataDir 'logs'

function New-MiAction([string]$MiArguments, [string]$LogName) {
    # pythonw.exe is Python without a console, so a run shows no window. (The first version
    # went through cmd.exe to write the log, which put a black window on screen for the length
    # of every run.) marketintel.background opens the log file itself and creates the log
    # folder on every run. Creating the folder here is not enough: when this script is started
    # from inside a packaged app (the Claude desktop app is one), a folder made under AppData
    # lands in that app's private copy and does not exist for the task (found on 2026-12-07).
    $log = Join-Path $logDir $LogName
    New-ScheduledTaskAction -Execute $pythonw `
        -Argument "-m marketintel.background --log `"$log`" $MiArguments" `
        -WorkingDirectory $projectRoot
}

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

# Collector: every 15 minutes, starting one minute from now.
$collectTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName 'MarketIntel-Collect' -Force `
    -Description "Market Intel: run due collection jobs ($Source)" `
    -Action (New-MiAction "collect --source $Source" 'collect.log') `
    -Trigger $collectTrigger -Settings $settings | Out-Null
Write-Host "Registered MarketIntel-Collect (every 15 min, source: $Source)"

# Backup: daily. `backup create` also restores the copy to a temp file and checks it.
$backupTrigger = New-ScheduledTaskTrigger -Daily -At '03:30'
Register-ScheduledTask -TaskName 'MarketIntel-Backup' -Force `
    -Description "Market Intel: daily verified backup of the $db database" `
    -Action (New-MiAction "backup create --db $db" 'backup.log') `
    -Trigger $backupTrigger -Settings $settings | Out-Null
Write-Host "Registered MarketIntel-Backup (daily 03:30, database: $db)"

Write-Host ''
Write-Host "Data:    $dataDir"
Write-Host "Logs:    $logDir"
Write-Host 'Check:   py -m uv run mi health --db' $db
Write-Host 'Remove:  .\scripts\Register-Tasks.ps1 -Remove'
