[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$OverlayArchivePath,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{64}$')]
    [string]$OverlayArchiveSha256,

    [Parameter(Mandatory = $true)]
    [string]$CaddyArchivePath,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{128}$')]
    [string]$CaddyArchiveSha512,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9.-]{1,253}$')]
    [string]$PublicHost,

    [string]$Root = 'C:\qa\phase0-v3',
    [string]$PythonExecutable = 'C:\qa\phase0-v3\current\venv\Scripts\python.exe',
    [string]$ElectronExecutable = 'C:\qa\electron\electron.exe',
    [string]$DesktopExecutable = (
        'C:\Users\qaadmin\AppData\Local\InnervisionDesktop\' +
        'app-0.3.6\Innervision Desktop.exe'
    ),
    [string]$TargetUser = "$env:COMPUTERNAME\qaadmin",
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$')]
    [string]$CodeRevision = 'unknown',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$AgentVersion = 'unknown'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

Add-Type -AssemblyName System.IO.Compression.FileSystem
$maximumEntries = 2000
$maximumUncompressedBytes = 64MB

function Resolve-RequiredFile {
    param([string]$Path, [string]$Description)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Description is missing."
    }
    return (Resolve-Path -LiteralPath $Path).Path
}

function Assert-SafeArchive {
    param([string]$Path)
    $archive = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        if ($archive.Entries.Count -gt $maximumEntries) {
            throw 'Overlay archive contains too many entries.'
        }
        [long]$uncompressedBytes = 0
        foreach ($entry in $archive.Entries) {
            $uncompressedBytes += $entry.Length
            if ($uncompressedBytes -gt $maximumUncompressedBytes) {
                throw 'Overlay archive is too large when expanded.'
            }
            $name = $entry.FullName.Replace('\', '/')
            if (
                [string]::IsNullOrWhiteSpace($name) -or
                $name.StartsWith('/') -or
                $name.Contains('../') -or
                $name.Contains('/..') -or
                $name.Contains(':') -or
                -not ($name.StartsWith('analyzer/') -or $name.StartsWith('scripts/'))
            ) {
                throw 'Overlay archive contains an unsafe entry.'
            }
        }
    } finally {
        $archive.Dispose()
    }
}

$overlay = Resolve-RequiredFile $OverlayArchivePath 'Fixture overlay archive'
$caddy = Resolve-RequiredFile $CaddyArchivePath 'Caddy archive'
if (-not (Get-FileHash -LiteralPath $overlay -Algorithm SHA256).Hash.Equals(
    $OverlayArchiveSha256,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Fixture overlay SHA-256 does not match.'
}
if (-not (Get-FileHash -LiteralPath $caddy -Algorithm SHA512).Hash.Equals(
    $CaddyArchiveSha512,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Caddy archive SHA-512 does not match.'
}
Assert-SafeArchive -Path $overlay

$sourceRoot = Join-Path $Root 'current\source'
$analyzerRoot = Join-Path $sourceRoot 'analyzer'
$staging = Join-Path $Root ('fixture-overlay-' + [guid]::NewGuid().ToString('N'))
try {
    Expand-Archive -LiteralPath $overlay -DestinationPath $staging
    foreach ($relative in @(
        'analyzer\analyzer\worker.py',
        'analyzer\analyzer\fixtures\schema.py',
        'analyzer\analyzer\fixtures\matrix.yaml',
        'analyzer\analyzer\fixtures\runner.py',
        'analyzer\analyzer\fixtures\bundle.py',
        'analyzer\analyzer\fixtures\materialize.py',
        'analyzer\analyzer\fixtures\control.py',
        'analyzer\analyzer\fixtures\control_ui.py',
        'scripts\windows-fixture-control-run.ps1',
        'scripts\windows-fixture-control-install.ps1'
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $staging $relative) -PathType Leaf)) {
            throw "Overlay is missing required file $relative."
        }
    }
    foreach ($scriptName in @(
        'windows-fixture-control-run.ps1',
        'windows-fixture-control-install.ps1'
    )) {
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile(
            (Join-Path $staging "scripts\$scriptName"),
            [ref]$tokens,
            [ref]$errors
        )
        if (@($errors).Count -ne 0) {
            throw "$scriptName failed PowerShell syntax validation."
        }
    }

    [System.IO.Directory]::CreateDirectory(
        (Join-Path $analyzerRoot 'analyzer\fixtures')
    ) | Out-Null
    [System.IO.Directory]::CreateDirectory((Join-Path $sourceRoot 'scripts')) | Out-Null
    Copy-Item -LiteralPath (Join-Path $staging 'analyzer\analyzer\worker.py') `
        -Destination (Join-Path $analyzerRoot 'analyzer\worker.py') -Force
    Get-ChildItem -LiteralPath (Join-Path $staging 'analyzer\analyzer\fixtures') -File |
        ForEach-Object {
            Copy-Item -LiteralPath $_.FullName `
                -Destination (
                    Join-Path (Join-Path $analyzerRoot 'analyzer\fixtures') $_.Name
                ) -Force
        }
    Get-ChildItem -LiteralPath (Join-Path $staging 'scripts') -File |
        ForEach-Object {
            Copy-Item -LiteralPath $_.FullName `
                -Destination (Join-Path (Join-Path $sourceRoot 'scripts') $_.Name) -Force
        }
} finally {
    if (Test-Path -LiteralPath $staging) {
        Remove-Item -LiteralPath $staging -Recurse -Force
    }
}

$resolvedPython = Resolve-RequiredFile $PythonExecutable 'Worker Python interpreter'
$env:PYTHONPATH = $analyzerRoot
$deployedRegistry = Join-Path $analyzerRoot 'analyzer\fixtures\matrix.yaml'
& $resolvedPython `
    '-c' `
    'import sys; from pathlib import Path; from analyzer.fixtures.schema import load_fixture_registry; r=load_fixture_registry(Path(sys.argv[1])); assert len(r.cases)==14' `
    $deployedRegistry
if ($LASTEXITCODE -ne 0) { throw 'Deployed fixture registry validation failed.' }

$installer = Join-Path $sourceRoot 'scripts\windows-fixture-control-install.ps1'
& $installer `
    -PublicHost $PublicHost `
    -CaddyArchivePath $caddy `
    -CaddyArchiveSha512 $CaddyArchiveSha512 `
    -Root $Root `
    -PythonExecutable $resolvedPython `
    -ElectronExecutable $ElectronExecutable `
    -DesktopExecutable $DesktopExecutable `
    -TargetUser $TargetUser `
    -CodeRevision $CodeRevision `
    -AgentVersion $AgentVersion
if ($LASTEXITCODE -ne 0) { throw 'Fixture-control installer failed.' }
