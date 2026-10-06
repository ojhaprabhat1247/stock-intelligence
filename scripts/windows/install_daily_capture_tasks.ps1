<#
.SYNOPSIS
Registers (or re-registers) the two weekday capture tasks for the current user.

.DESCRIPTION
Creates \StockIntelligence\StockIntelligence-DailyBarCapture-1730 and -2100, which run
run_daily_capture.ps1 at 17:30 and 21:00 IST. No administrator rights are needed: the tasks run
as the current user while logged on (LogonType Interactive), with StartWhenAvailable so a run
missed while the machine slept starts later; the job itself refuses expired or unsettled sessions.
Re-running replaces the tasks (idempotent). Trading-day logic is NOT encoded here.
-BroadUniverse (opt-in) re-registers the same two tasks for broad current-universe capture; it
requires -Provider ANGEL_ONE, needs no symbols file and uses a longer task time limit. Without it
the fixed symbols-file tasks are registered exactly as before.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "",
    [string]$SymbolsFile = "config\capture_symbols.txt",
    [string]$Benchmarks = "^NSEI",
    [string]$Provider = "YAHOO",
    [string]$ArchiveRoot = "storage\historical_archive",
    [string]$LogDir = "logs\capture",
    [switch]$IncludeWeekends,
    [switch]$BroadUniverse,
    [int]$BatchSize = 50
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "capture_common.ps1")

$RepoRoot = Resolve-CaptureRepoRoot -RepoRoot $RepoRoot
$python = Resolve-CapturePython -RepoRoot $RepoRoot
if ($null -eq $python) { throw "Python not found: create .venv in the repository root first." }
if ($BroadUniverse) {
    if ($Provider.Trim().ToUpperInvariant() -ne "ANGEL_ONE") {
        throw "-BroadUniverse requires -Provider ANGEL_ONE."
    }
} elseif (-not (Test-Path -LiteralPath (Resolve-CapturePath -RepoRoot $RepoRoot -Path $SymbolsFile) -PathType Leaf)) {
    throw "Symbols file not found: copy config\capture_symbols.example.txt to $SymbolsFile and edit it."
}

if ($BroadUniverse) {
    $generator = @("-m", "app.historical_data.broad_capture_schedule", "--repo-root", $RepoRoot,
        "--batch-size", "$BatchSize", "--benchmarks", $Benchmarks, "--provider", $Provider,
        "--archive-root", $ArchiveRoot, "--log-dir", $LogDir)
} else {
    $generator = @("-m", "app.historical_data.capture_schedule", "--repo-root", $RepoRoot,
        "--symbols-file", $SymbolsFile, "--benchmarks", $Benchmarks, "--provider", $Provider,
        "--archive-root", $ArchiveRoot, "--log-dir", $LogDir)
}
if ($IncludeWeekends) { $generator += "--include-weekends" }
Push-Location -LiteralPath $RepoRoot
try {
    $json = & $python @generator
    if ($LASTEXITCODE -ne 0) { throw "Task definition generation failed (exit $LASTEXITCODE)." }
} finally {
    Pop-Location
}
$definitions = ($json | Out-String) | ConvertFrom-Json

$ist = $null
foreach ($id in @("India Standard Time", "Asia/Kolkata")) {
    try { $ist = [TimeZoneInfo]::FindSystemTimeZoneById($id); break } catch { }
}
if ($null -eq $ist) { throw "IST time zone not found on this machine." }

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
foreach ($definition in $definitions) {
    $today = [DateTime]::Today.ToString("yyyy-MM-dd")
    $istTime = [DateTime]::ParseExact("$today $($definition.time_ist)", "yyyy-MM-dd HH:mm",
        [Globalization.CultureInfo]::InvariantCulture)
    $localTime = [TimeZoneInfo]::ConvertTime($istTime, $ist, [TimeZoneInfo]::Local)
    if ($localTime.Date -ne $istTime.Date) {
        throw "Converting $($definition.time_ist) IST to local time changes the weekday; schedule manually."
    }
    $action = New-ScheduledTaskAction -Execute $definition.execute -Argument $definition.arguments `
        -WorkingDirectory $definition.working_directory
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $definition.days -At $localTime
    $limitHours = 1
    if ($null -ne $definition.PSObject.Properties["execution_limit_hours"]) {
        $limitHours = [int]$definition.execution_limit_hours
    }
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Hours $limitHours) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $definition.name -TaskPath $definition.task_path -Action $action `
        -Trigger $trigger -Settings $settings -Principal $principal -Force `
        -Description "Verified daily bar capture attempt at $($definition.time_ist) IST" | Out-Null
    Write-Output ("Registered {0}{1} at {2} local ({3} IST)" -f $definition.task_path, $definition.name,
        $localTime.ToString("HH:mm"), $definition.time_ist)
}
