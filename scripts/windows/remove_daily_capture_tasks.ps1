<#
.SYNOPSIS
Removes the daily capture tasks registered by install_daily_capture_tasks.ps1 (safe to re-run).
Archive data, receipts and logs are left untouched.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "capture_common.ps1")

foreach ($name in $CaptureTaskNames) {
    $task = Get-ScheduledTask -TaskName $name -TaskPath $CaptureTaskPath -ErrorAction SilentlyContinue
    if ($null -ne $task) {
        Unregister-ScheduledTask -TaskName $name -TaskPath $CaptureTaskPath -Confirm:$false
        Write-Output "Removed $CaptureTaskPath$name"
    } else {
        Write-Output "Not registered: $CaptureTaskPath$name"
    }
}
