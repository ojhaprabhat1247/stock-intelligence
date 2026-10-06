<#
.SYNOPSIS
Runs one daily verified bar capture attempt and appends its output to a dated log.

.DESCRIPTION
Invoked by Task Scheduler at 17:30 and 21:00 IST. The capture job itself decides whether the
latest completed NSE session is capturable (holidays, special sessions, settlement delay,
capture window); this script only runs it from the repository root, logs stdout/stderr and
returns the job's exit code (0 completed, 1 partial, 2 blocked, 3 corrupt/lock ambiguous).
With -BroadUniverse (opt-in) it runs app.historical_data.broad_capture_runner over the current
NSE cash-equity universe instead (ANGEL_ONE only, no symbols file) and writes the missing
symbols of the session to broad_missing_<date>.txt in the log directory.
No environment variables or credentials are printed.
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "",
    [string]$SymbolsFile = "config\capture_symbols.txt",
    [string]$Benchmarks = "^NSEI",
    [string]$Provider = "YAHOO",
    [string]$ArchiveRoot = "storage\historical_archive",
    [string]$LogDir = "logs\capture",
    [switch]$BroadUniverse,
    [int]$BatchSize = 50
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "capture_common.ps1")

$RepoRoot = Resolve-CaptureRepoRoot -RepoRoot $RepoRoot
Set-Location -LiteralPath $RepoRoot
$logDirectory = Resolve-CapturePath -RepoRoot $RepoRoot -Path $LogDir
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$logFile = Join-Path $logDirectory ("daily_capture_{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
$opsLog = Join-Path $logDirectory "capture_ops.jsonl"

function Write-CaptureLog {
    param([string]$Message)
    Add-Content -LiteralPath $logFile -Value $Message -Encoding UTF8
}

$started = (Get-Date).ToString("o")
Write-CaptureLog "=== capture start $started repo=`"$RepoRoot`""

$python = Resolve-CapturePython -RepoRoot $RepoRoot
if ($null -eq $python) {
    Write-CaptureLog "=== capture end $((Get-Date).ToString('o')) exit=2 reason=PYTHON_NOT_FOUND"
    exit 2
}
if ($BroadUniverse) {
    $missingFile = Join-Path $logDirectory ("broad_missing_{0}.txt" -f (Get-Date -Format "yyyy-MM-dd"))
    $arguments = @("-m", "app.historical_data.broad_capture_runner",
        "--provider", $Provider,
        "--batch-size", "$BatchSize",
        "--archive-root", (Resolve-CapturePath -RepoRoot $RepoRoot -Path $ArchiveRoot),
        "--output-missing", $missingFile,
        "--ops-log", $opsLog)
} else {
    $symbolsPath = Resolve-CapturePath -RepoRoot $RepoRoot -Path $SymbolsFile
    if (-not (Test-Path -LiteralPath $symbolsPath -PathType Leaf)) {
        Write-CaptureLog "=== capture end $((Get-Date).ToString('o')) exit=2 reason=SYMBOLS_FILE_MISSING (copy config\capture_symbols.example.txt)"
        exit 2
    }
    $arguments = @("-m", "app.historical_data.capture_runner",
        "--symbols-file", $symbolsPath,
        "--provider", $Provider,
        "--archive-root", (Resolve-CapturePath -RepoRoot $RepoRoot -Path $ArchiveRoot),
        "--ops-log", $opsLog)
}
if (-not [string]::IsNullOrWhiteSpace($Benchmarks)) {
    $arguments += @("--benchmarks", $Benchmarks)
}

$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$ErrorActionPreference = "Continue"
& $python @arguments 2>&1 | ForEach-Object { "$_" } | Add-Content -LiteralPath $logFile -Encoding UTF8
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 2 }
$ErrorActionPreference = "Stop"

Write-CaptureLog "=== capture end $((Get-Date).ToString('o')) exit=$code"
exit $code
