# Shared helpers for the daily capture scripts. Contains no credentials.
$CaptureTaskPath = "\StockIntelligence\"
$CaptureTaskNames = @("StockIntelligence-DailyBarCapture-1730", "StockIntelligence-DailyBarCapture-2100")

function Resolve-CaptureRepoRoot {
    param([string]$RepoRoot)
    if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
        $RepoRoot = Join-Path $PSScriptRoot "..\.."
    }
    return (Resolve-Path -LiteralPath $RepoRoot).ProviderPath
}

function Resolve-CapturePython {
    param([Parameter(Mandatory = $true)][string]$RepoRoot)
    $candidates = @(
        (Join-Path $RepoRoot ".venv\Scripts\python.exe"),
        (Join-Path (Join-Path (Join-Path $RepoRoot ".venv") "bin") "python")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    $fallback = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $fallback) { return $fallback.Source }
    return $null
}

function Resolve-CapturePath {
    param([Parameter(Mandatory = $true)][string]$RepoRoot, [Parameter(Mandatory = $true)][string]$Path)
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return (Join-Path $RepoRoot $Path)
}
