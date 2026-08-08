[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$TaskName = 'Innervision Synth Worker',
    [string]$LauncherPath = (Join-Path $PSScriptRoot 'windows-worker-run.ps1'),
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

function ConvertTo-TaskActionArgument {
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyString()]
        [string]$Value
    )

    if ($Value.Length -gt 0 -and $Value -notmatch '[\s"]') {
        return $Value
    }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq [char]92) {
            $backslashes += 1
            continue
        }
        if ($character -eq [char]34) {
            if ($backslashes -gt 0) {
                [void]$builder.Append(('\' * ($backslashes * 2)))
            }
            [void]$builder.Append('\"')
            $backslashes = 0
            continue
        }
        if ($backslashes -gt 0) {
            [void]$builder.Append(('\' * $backslashes))
            $backslashes = 0
        }
        [void]$builder.Append($character)
    }
    if ($backslashes -gt 0) {
        [void]$builder.Append(('\' * ($backslashes * 2)))
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows Task Scheduler is required.'
}
$sessionId = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
if ($sessionId -le 0) {
    throw 'Register the worker task from the logged-in desktop session.'
}
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if ([string]::IsNullOrWhiteSpace($currentUser)) {
    throw 'The current Windows user identity could not be resolved.'
}

if (
    [double]::IsNaN($VerifySampleRate) -or
    [double]::IsInfinity($VerifySampleRate) -or
    $VerifySampleRate -lt 0.0 -or
    $VerifySampleRate -gt 1.0
) {
    throw '-VerifySampleRate must be finite and between zero and one.'
}
if ($PlaybackMode -eq 'deterministic') {
    if (-not [string]::IsNullOrWhiteSpace($GeminiModel)) {
        throw '-GeminiModel requires -PlaybackMode verified.'
    }
    if ($VerifySampleRate -ne 0.10) {
        throw '-VerifySampleRate is configurable only for verified playback.'
    }
} elseif (
    [string]::IsNullOrWhiteSpace($GeminiModel) -or
    $GeminiModel -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$'
) {
    throw 'Verified playback requires a safe explicit Gemini model identifier.'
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
}

$resolvedLauncher = Resolve-RequiredFile `
    -Path $LauncherPath `
    -Description 'Worker launcher'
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
$resolvedManifest = Resolve-RequiredFile `
    -Path $requestedManifest `
    -Description 'Catalog manifest'
if (-not (Test-ContainedPath -Path $resolvedManifest -Root $resolvedCatalogRoot)) {
    throw 'Catalog manifest must remain under the catalog root.'
}
$resolvedElectron = Resolve-RequiredFile `
    -Path $ElectronExecutable `
    -Description 'Electron executable'
$resolvedDesktop = Resolve-RequiredFile `
    -Path $DesktopExecutable `
    -Description 'Innervision Desktop executable'

if (Test-Path -LiteralPath $OutputRoot) {
    if (-not (Test-Path -LiteralPath $OutputRoot -PathType Container)) {
        throw 'Output root exists but is not a directory.'
    }
} else {
    New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
}
$outputItem = Get-Item -LiteralPath $OutputRoot
if (($outputItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw 'Output root cannot be a symbolic link or reparse point.'
}
$resolvedOutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path
$resolvedStopMarker = if ([string]::IsNullOrWhiteSpace($StopMarker)) {
    Join-Path $resolvedOutputRoot 'STOP'
} elseif ([System.IO.Path]::IsPathRooted($StopMarker)) {
    [System.IO.Path]::GetFullPath($StopMarker)
} else {
    [System.IO.Path]::GetFullPath((Join-Path $resolvedOutputRoot $StopMarker))
}
if (-not (Test-ContainedPath -Path $resolvedStopMarker -Root $resolvedOutputRoot)) {
    throw 'STOP marker must remain under the output root.'
}
if (Test-Path -LiteralPath $resolvedStopMarker -PathType Container) {
    throw 'STOP marker path cannot be a directory.'
}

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
    $resolvedPython = Resolve-RequiredFile `
        -Path $PythonExecutable `
        -Description 'Python executable'
    $resolvedSourceRoot = Resolve-RequiredDirectory `
        -Path $AnalyzerSourceRoot `
        -Description 'Analyzer source root'
    [void](Resolve-RequiredFile `
        -Path (Join-Path $resolvedSourceRoot 'analyzer\cli.py') `
        -Description 'Analyzer CLI source module')
    $resolvedAnalyzer = ''
} else {
    $resolvedAnalyzer = Resolve-AnalyzerCommand -RequestedCommand $AnalyzerExecutable
    $resolvedPython = ''
    $resolvedSourceRoot = ''
}

$actionTokens = @(
    '-NoLogo',
    '-NoProfile',
    '-ExecutionPolicy', 'Bypass',
    '-File', $resolvedLauncher,
    '-CatalogRoot', $resolvedCatalogRoot,
    '-OutputRoot', $resolvedOutputRoot,
    '-ManifestPath', $resolvedManifest,
    '-StopMarker', $resolvedStopMarker,
    '-ElectronExecutable', $resolvedElectron,
    '-DesktopExecutable', $resolvedDesktop,
    '-TargetEnvironment', $TargetEnvironment,
    '-PlaybackMode', $PlaybackMode,
    '-VerifySampleRate', $VerifySampleRate.ToString(
        'R',
        [System.Globalization.CultureInfo]::InvariantCulture
    ),
    '-RandomSeed', $RandomSeed.ToString(
        [System.Globalization.CultureInfo]::InvariantCulture
    ),
    '-RecentHistoryCount', $RecentHistoryCount.ToString(
        [System.Globalization.CultureInfo]::InvariantCulture
    )
)
if ($sourceMode) {
    $actionTokens += @(
        '-PythonExecutable', $resolvedPython,
        '-AnalyzerSourceRoot', $resolvedSourceRoot
    )
} else {
    $actionTokens += @('-AnalyzerExecutable', $resolvedAnalyzer)
}
if ($PlaybackMode -eq 'verified') {
    $actionTokens += @('-GeminiModel', $GeminiModel)
}
if (-not [string]::IsNullOrWhiteSpace($TargetAuthUrl)) {
    $actionTokens += @(
        '-TargetAuthUrl', $TargetAuthUrl,
        '-TargetAuthEnvironmentVariable', $TargetAuthEnvironmentVariable
    )
}
$actionArgumentLine = (
    $actionTokens |
        ForEach-Object { ConvertTo-TaskActionArgument -Value ([string]$_) }
) -join ' '

$powerShellExecutable = Join-Path (
    [Environment]::GetFolderPath([Environment+SpecialFolder]::System)
) 'WindowsPowerShell\v1.0\powershell.exe'
$powerShellExecutable = Resolve-RequiredFile `
    -Path $powerShellExecutable `
    -Description 'Windows PowerShell executable'

$action = New-ScheduledTaskAction `
    -Execute $powerShellExecutable `
    -Argument $actionArgumentLine `
    -WorkingDirectory (Split-Path -Parent $resolvedLauncher)
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
$principal = New-ScheduledTaskPrincipal `
    -UserId $currentUser `
    -LogonType Interactive `
    -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$task = New-ScheduledTask `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $settings `
    -Description 'Runs the Innervision synth worker in the logged-in user session.'

Register-ScheduledTask `
    -TaskName $TaskName `
    -InputObject $task `
    -Force |
        Out-Null

Write-Host "Registered scheduled task '$TaskName' for $currentUser at logon."
