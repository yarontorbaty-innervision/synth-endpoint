[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Start", "Stop")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$DesktopExecutable
)

$ErrorActionPreference = "Stop"
$desktopPath = [IO.Path]::GetFullPath($DesktopExecutable)
if (-not (Test-Path -LiteralPath $desktopPath -PathType Leaf)) {
    throw "desktop_executable_missing"
}

$primary = @(
    Get-CimInstance Win32_Process |
        Where-Object {
            $_.Name -eq "Innervision Desktop.exe" -and
            $_.ExecutablePath -and
            $_.CommandLine -notmatch "--type=" -and
            [IO.Path]::GetFullPath($_.ExecutablePath) -eq $desktopPath
        }
)
if ($primary.Count -eq 0) {
    throw "desktop_primary_not_running"
}

$flag = if ($Action -eq "Start") { "--start-recording" } else { "--stop-recording" }
$process = Start-Process `
    -FilePath $desktopPath `
    -ArgumentList $flag `
    -WorkingDirectory (Split-Path -Parent $desktopPath) `
    -PassThru
if (-not $process.WaitForExit(30000)) {
    throw "desktop_recording_control_timeout"
}
if ($process.ExitCode -ne 0) {
    throw "desktop_recording_control_failed:$($process.ExitCode)"
}
