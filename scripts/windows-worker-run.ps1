[CmdletBinding()]
param(
    [string]$CatalogRoot = 'C:\qa\synth-catalog',
    [string]$OutputRoot = 'C:\qa\rotator-output',
    [string]$ManifestPath = '',
    [string]$StopMarker = '',
    [string]$ElectronExecutable = 'C:\qa\electron\electron.exe',
    [string]$DesktopExecutable = (
        Join-Path $env:LOCALAPPDATA (
            'InnervisionDesktop\app-0.3.5\Innervision Desktop.exe'
        )
    ),
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$TargetEnvironment = 'stage',
    [ValidateSet('deterministic', 'verified')]
    [string]$PlaybackMode = 'deterministic',
    [string]$GeminiModel = '',
    [ValidateRange(0.0, 1.0)]
    [double]$VerifySampleRate = 0.10,
    [ValidateRange(0, 2147483647)]
    [int]$RandomSeed = 1,
    [ValidateRange(0, 1000000)]
    [int]$RecentHistoryCount = 12,
    [string]$TargetAuthUrl = '',
    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]*$')]
    [string]$TargetAuthEnvironmentVariable = 'SYNTH_TARGET_AUTH_TOKEN',
    [string]$AnalyzerExecutable = 'innervision-analyze',
    [string]$PythonExecutable = '',
    [string]$AnalyzerSourceRoot = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Resolve-RequiredDirectory {
    param(
        [string]$Path,
        [string]$Description
    )

    if (
        [string]::IsNullOrWhiteSpace($Path) -or
        -not (Test-Path -LiteralPath $Path -PathType Container)
    ) {
        throw "$Description does not exist."
    }
    return (Resolve-Path -LiteralPath $Path).Path
}

function Resolve-RequiredFile {
    param(
        [string]$Path,
        [string]$Description
    )

    if (
        [string]::IsNullOrWhiteSpace($Path) -or
        -not (Test-Path -LiteralPath $Path -PathType Leaf)
    ) {
        throw "$Description does not exist."
    }
    return (Resolve-Path -LiteralPath $Path).Path
}

function Test-ContainedPath {
    param(
        [string]$Path,
        [string]$Root
    )

    $separator = [System.IO.Path]::DirectorySeparatorChar
    $prefix = $Root
    if (-not $prefix.EndsWith([string]$separator)) {
        $prefix += $separator
    }
    return (
        $Path.Equals($Root, [System.StringComparison]::OrdinalIgnoreCase) -or
        $Path.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
    )
}

function Resolve-AnalyzerCommand {
    param([string]$RequestedCommand)

    if (Test-Path -LiteralPath $RequestedCommand -PathType Leaf) {
        return (Resolve-Path -LiteralPath $RequestedCommand).Path
    }
    if (
        [string]::IsNullOrWhiteSpace($RequestedCommand) -or
        $RequestedCommand.IndexOfAny(
            [System.IO.Path]::GetInvalidPathChars()
        ) -ge 0
    ) {
        throw 'Analyzer executable is invalid.'
    }
    $command = Get-Command `
        -Name $RequestedCommand `
        -CommandType Application `
        -ErrorAction SilentlyContinue |
            Select-Object -First 1
    if ($null -eq $command -or [string]::IsNullOrWhiteSpace($command.Source)) {
        throw 'The innervision-analyze executable could not be resolved.'
    }
    return $command.Source
}

function Assert-SafeHttpsUrl {
    param(
        [string]$Value,
        [string]$Description
    )

    $uri = $null
    if (-not [System.Uri]::TryCreate(
        $Value,
        [System.UriKind]::Absolute,
        [ref]$uri
    )) {
        throw "$Description must be an absolute HTTPS URL."
    }
    if (-not $uri.Scheme.Equals(
        'https',
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw "$Description must use HTTPS."
    }
    if (
        [string]::IsNullOrWhiteSpace($uri.Host) -or
        -not [string]::IsNullOrEmpty($uri.UserInfo) -or
        -not [string]::IsNullOrEmpty($uri.Query) -or
        -not [string]::IsNullOrEmpty($uri.Fragment)
    ) {
        throw "$Description cannot contain user info, a query, or a fragment."
    }
}

function Test-ReservedTargetAuthEnvironmentVariable {
    param([string]$Name)

    $reservedNames = @(
        'APPDATA',
        'COMSPEC',
        'DISPLAY',
        'HOME',
        'HOMEDRIVE',
        'HOMEPATH',
        'LANG',
        'LC_ALL',
        'LOCALAPPDATA',
        'PATH',
        'PATHEXT',
        'PROGRAMDATA',
        'PROGRAMFILES',
        'PROGRAMFILES(X86)',
        'PYTHONIOENCODING',
        'PYTHONUTF8',
        'SYSTEMROOT',
        'TEMP',
        'TMP',
        'TMPDIR',
        'USERPROFILE',
        'WAYLAND_DISPLAY',
        'WINDIR',
        'XAUTHORITY',
        'ANTHROPIC_API_KEY',
        'AWS_ACCESS_KEY_ID',
        'AWS_SECRET_ACCESS_KEY',
        'AWS_SESSION_TOKEN',
        'AZURE_OPENAI_API_KEY',
        'COHERE_API_KEY',
        'GEMINI_API_KEY',
        'GOOGLE_API_KEY',
        'GOOGLE_APPLICATION_CREDENTIALS',
        'GROQ_API_KEY',
        'HF_TOKEN',
        'HUGGINGFACE_HUB_TOKEN',
        'MISTRAL_API_KEY',
        'OPENAI_API_KEY',
        'OPENROUTER_API_KEY',
        'XAI_API_KEY'
    )
    foreach ($reservedName in $reservedNames) {
        if ($Name.Equals(
            $reservedName,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            return $true
        }
    }
    return $false
}

function Test-FiniteUnitInterval {
    param([double]$Value)

    return (
        -not [double]::IsNaN($Value) -and
        -not [double]::IsInfinity($Value) -and
        $Value -ge 0.0 -and
        $Value -le 1.0
    )
}

if (-not (Test-FiniteUnitInterval -Value $VerifySampleRate)) {
    throw '-VerifySampleRate must be finite and between zero and one.'
}
if ($PlaybackMode -eq 'deterministic') {
    if (-not [string]::IsNullOrWhiteSpace($GeminiModel)) {
        throw '-GeminiModel requires -PlaybackMode verified.'
    }
    if ($VerifySampleRate -ne 0.10) {
        throw '-VerifySampleRate is configurable only for verified playback.'
    }
} else {
    if (
        [string]::IsNullOrWhiteSpace($GeminiModel) -or
        $GeminiModel -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$'
    ) {
        throw 'Verified playback requires a safe explicit Gemini model identifier.'
    }
    if ([string]::IsNullOrWhiteSpace($env:GEMINI_API_KEY)) {
        throw 'Verified playback requires GEMINI_API_KEY in the inherited environment.'
    }
}
if (-not [string]::IsNullOrWhiteSpace($TargetAuthUrl)) {
    if (
        Test-ReservedTargetAuthEnvironmentVariable `
            -Name $TargetAuthEnvironmentVariable
    ) {
        throw (
            'Target authentication environment variable must not reuse a ' +
            'child-runtime or provider credential name.'
        )
    }
    Assert-SafeHttpsUrl `
        -Value $TargetAuthUrl `
        -Description 'Target authentication URL'
    $targetAuthValue = [Environment]::GetEnvironmentVariable(
        $TargetAuthEnvironmentVariable,
        'Process'
    )
    if ([string]::IsNullOrWhiteSpace($targetAuthValue)) {
        throw 'Target authentication requires its named inherited environment variable.'
    }
    $targetAuthValue = $null
}

$resolvedCatalogRoot = Resolve-RequiredDirectory `
    -Path $CatalogRoot `
    -Description 'Catalog root'

$requestedManifest = if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    Join-Path $resolvedCatalogRoot 'manifest.json'
} elseif ([System.IO.Path]::IsPathRooted($ManifestPath)) {
    $ManifestPath
} else {
    Join-Path $resolvedCatalogRoot $ManifestPath
}
$manifestItem = Get-Item -LiteralPath $requestedManifest -ErrorAction SilentlyContinue
if (
    $null -ne $manifestItem -and
    ($manifestItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
) {
    throw 'Catalog manifest cannot be a symbolic link or reparse point.'
}
$resolvedManifestPath = Resolve-RequiredFile `
    -Path $requestedManifest `
    -Description 'Catalog manifest'
if (-not (Test-ContainedPath -Path $resolvedManifestPath -Root $resolvedCatalogRoot)) {
    throw 'Catalog manifest must remain under the catalog root.'
}

if (Test-Path -LiteralPath $OutputRoot) {
    if (-not (Test-Path -LiteralPath $OutputRoot -PathType Container)) {
        throw 'Output root exists but is not a directory.'
    }
} else {
    New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
}
$resolvedOutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path
$outputItem = Get-Item -LiteralPath $resolvedOutputRoot
if (($outputItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw 'Output root cannot be a symbolic link or reparse point.'
}

$requestedStopMarker = if ([string]::IsNullOrWhiteSpace($StopMarker)) {
    Join-Path $resolvedOutputRoot 'STOP'
} elseif ([System.IO.Path]::IsPathRooted($StopMarker)) {
    $StopMarker
} else {
    Join-Path $resolvedOutputRoot $StopMarker
}
$resolvedStopMarker = [System.IO.Path]::GetFullPath($requestedStopMarker)
if (-not (Test-ContainedPath -Path $resolvedStopMarker -Root $resolvedOutputRoot)) {
    throw 'STOP marker must remain under the output root.'
}
if (Test-Path -LiteralPath $resolvedStopMarker -PathType Container) {
    throw 'STOP marker path cannot be a directory.'
}
$stopParent = Split-Path -Parent $resolvedStopMarker
if (-not (Test-Path -LiteralPath $stopParent -PathType Container)) {
    throw 'STOP marker parent directory does not exist.'
}

$resolvedElectronExecutable = Resolve-RequiredFile `
    -Path $ElectronExecutable `
    -Description 'Electron executable'
$resolvedDesktopExecutable = Resolve-RequiredFile `
    -Path $DesktopExecutable `
    -Description 'Innervision Desktop executable'

$sourceMode = (
    -not [string]::IsNullOrWhiteSpace($PythonExecutable) -or
    -not [string]::IsNullOrWhiteSpace($AnalyzerSourceRoot)
)
if ($sourceMode) {
    if (
        [string]::IsNullOrWhiteSpace($PythonExecutable) -or
        [string]::IsNullOrWhiteSpace($AnalyzerSourceRoot)
    ) {
        throw '-PythonExecutable and -AnalyzerSourceRoot must be supplied together.'
    }
    $resolvedCommand = Resolve-RequiredFile `
        -Path $PythonExecutable `
        -Description 'Python executable'
    $resolvedSourceRoot = Resolve-RequiredDirectory `
        -Path $AnalyzerSourceRoot `
        -Description 'Analyzer source root'
    [void](Resolve-RequiredFile `
        -Path (Join-Path $resolvedSourceRoot 'analyzer\cli.py') `
        -Description 'Analyzer CLI source module')
    $workingDirectory = $resolvedSourceRoot
    $arguments = @('-m', 'analyzer.cli')
} else {
    $resolvedCommand = Resolve-AnalyzerCommand -RequestedCommand $AnalyzerExecutable
    $workingDirectory = $PSScriptRoot
    $arguments = @()
}

$invariantCulture = [System.Globalization.CultureInfo]::InvariantCulture
$arguments += @(
    'worker',
    'run',
    '--catalog-root', $resolvedCatalogRoot,
    '--output-root', $resolvedOutputRoot,
    '--manifest', $resolvedManifestPath,
    '--electron-executable', $resolvedElectronExecutable,
    '--desktop-executable', $resolvedDesktopExecutable,
    '--target-environment', $TargetEnvironment,
    '--playback-mode', $PlaybackMode,
    '--random-seed', $RandomSeed.ToString($invariantCulture),
    '--recent-history-count', $RecentHistoryCount.ToString($invariantCulture),
    '--stop-marker', $resolvedStopMarker
)
if ($PlaybackMode -eq 'verified') {
    $arguments += @(
        '--gemini-model', $GeminiModel,
        '--verify-sample-rate', $VerifySampleRate.ToString('R', $invariantCulture)
    )
}
if (-not [string]::IsNullOrWhiteSpace($TargetAuthUrl)) {
    $arguments += @(
        '--target-auth-url', $TargetAuthUrl,
        '--target-auth-token-env', $TargetAuthEnvironmentVariable
    )
}

# Deliberately do not print or persist the command line. The child inherits
# credentials from this process environment; no credential value is in argv.
$exitCode = 1
Push-Location -LiteralPath $workingDirectory
try {
    & $resolvedCommand @arguments
    if ($null -ne $LASTEXITCODE) {
        $exitCode = [int]$LASTEXITCODE
    }
} catch {
    [Console]::Error.WriteLine('Windows worker launcher failed to start the worker.')
    $exitCode = 1
} finally {
    Pop-Location
}
exit $exitCode
