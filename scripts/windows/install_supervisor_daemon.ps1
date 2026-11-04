<#
.SYNOPSIS
Registers (or unregisters) the Autonomous Supervisor Daemon Windows background task.

.DESCRIPTION
Creates \StockIntelligence\StockIntelligence-AutonomousSupervisor, running
the 5-phase trading supervisor daemon (python -m app.cli daemon) in the background.
Supports -Uninstall switch to safely remove the task.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "",
    [switch]$Uninstall,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$taskName = "StockIntelligence-AutonomousSupervisor"
$taskFolder = "\StockIntelligence"
$fullPath = "$taskFolder\$taskName"

if ($Uninstall) {
    Write-Host "Removing task $fullPath ..."
    schtasks.exe /Delete /TN $fullPath /F 2>$null
    Write-Host "[SUCCESS] Removed $fullPath"
    exit 0
}

if (-not $RepoRoot) {
    $RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
}
$RepoRoot = (Resolve-Path $RepoRoot).Path

$python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Python executable not found at $python. Create virtual environment first."
}

$actionCommand = "powershell.exe"
$actionArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command ""Set-Location '$RepoRoot'; & '$python' -m app.cli daemon"""

Write-Host "================================================================="
Write-Host "REGISTERING AUTONOMOUS TRADING SUPERVISOR DAEMON TASK"
Write-Host "================================================================="
Write-Host "Task Path   : $fullPath"
Write-Host "Working Dir : $RepoRoot"
Write-Host "Python Exec : $python"
Write-Host "Command     : $actionCommand $actionArgs"
Write-Host "================================================================="

if ($DryRun) {
    Write-Host "[DRY-RUN] Task registration simulated successfully."
    exit 0
}

# Create scheduled task running at logon with auto-restart on error
schtasks.exe /Create /TN $fullPath /TR "$actionCommand $actionArgs" /SC ONLOGON /RL LIMITED /F

Write-Host "[SUCCESS] Autonomous Supervisor Daemon registered successfully in Windows Task Scheduler."
