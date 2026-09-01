[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PythonExecutable,

    [Parameter(Mandatory = $true)]
    [string]$SourceRoot,

    [Parameter(Mandatory = $true)]
    [string]$ConfigPath,

    [Parameter(Mandatory = $true)]
    [string]$LogPath
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

foreach ($path in @($PythonExecutable, $ConfigPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Required fixture-control file is missing."
    }
}
if (-not (Test-Path -LiteralPath $SourceRoot -PathType Container)) {
    throw 'Fixture-control source root is missing.'
}

$resolvedPython = (Resolve-Path -LiteralPath $PythonExecutable).Path
$resolvedSource = (Resolve-Path -LiteralPath $SourceRoot).Path
$resolvedConfig = (Resolve-Path -LiteralPath $ConfigPath).Path
$resolvedLog = [System.IO.Path]::GetFullPath($LogPath)
[System.IO.Directory]::CreateDirectory(
    [System.IO.Path]::GetDirectoryName($resolvedLog)
) | Out-Null

$env:PYTHONPATH = $resolvedSource
$env:PYTHONUTF8 = '1'
$errorLog = $resolvedLog + '.error'

while ($true) {
    try {
        & $resolvedPython `
            '-m' `
            'analyzer.fixtures.control' `
            '--config' `
            $resolvedConfig `
            1>> $resolvedLog `
            2>> $errorLog
        $exitCode = $LASTEXITCODE
        Add-Content -LiteralPath $resolvedLog -Encoding utf8 -Value (
            "fixture control exited with code $exitCode; restarting in 5 seconds"
        )
    } catch {
        Add-Content -LiteralPath $errorLog -Encoding utf8 -Value (
            "fixture control launcher error type: " + $_.Exception.GetType().Name
        )
    }
    Start-Sleep -Seconds 5
}
