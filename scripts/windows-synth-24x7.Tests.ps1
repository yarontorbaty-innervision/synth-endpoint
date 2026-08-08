[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$scriptPath = Join-Path $PSScriptRoot 'windows-synth-24x7.ps1'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $scriptPath,
    [ref]$tokens,
    [ref]$parseErrors
)

$assertionCount = 0
function Assert-True {
    param(
        [bool]$Condition,
        [string]$Message
    )

    $script:assertionCount += 1
    if (-not $Condition) {
        throw "Assertion failed: $Message"
    }
}

function Import-PureFunction {
    param([string]$Name)

    $functionAst = $ast.Find(
        {
            param($node)
            return (
                $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                $node.Name -eq $Name
            )
        },
        $true
    )
    Assert-True ($null -ne $functionAst) "function $Name exists"
    $functionPattern = '(?i)^function\s+' + [regex]::Escape($Name)
    $definition = $functionAst.Extent.Text -replace $functionPattern, (
        "function script:$Name"
    )
    Invoke-Expression $definition
}

Assert-True (@($parseErrors).Count -eq 0) (
    'worker parses without errors: ' +
    (($parseErrors | ForEach-Object { $_.Message }) -join '; ')
)

$source = [System.IO.File]::ReadAllText($scriptPath)
$parameterNames = @(
    $ast.ParamBlock.Parameters |
        ForEach-Object { $_.Name.VariablePath.UserPath }
)
$requiredParameters = @(
    'MinimumFreeDiskGB',
    'MinimumPrimaryDisplayWidth',
    'MinimumPrimaryDisplayHeight',
    'MinimumDisplayDpi',
    'MaximumDisplayDpi',
    'DesktopStabilitySeconds',
    'PreflightHttpTimeoutSeconds',
    'TargetAuthProbeUrl',
    'TargetAuthTokenEnvironmentVariable',
    'PlaybackMode',
    'GeminiModel'
)
foreach ($name in $requiredParameters) {
    Assert-True ($parameterNames -contains $name) "parameter $name exists"
}
foreach ($name in @('GeminiApiKey', 'TargetAuthToken', 'BearerToken')) {
    Assert-True ($parameterNames -notcontains $name) "secret parameter $name is absent"
}

$preflightIndex = $source.IndexOf("Write-State -Event 'preflight_passed'")
$manifestReadIndex = $source.IndexOf('$manifest = (')
$rotationIndex = $source.IndexOf("Write-State -Event 'rotation_started'")
Assert-True ($preflightIndex -ge 0) 'preflight_passed state event exists'
Assert-True ($manifestReadIndex -gt $preflightIndex) (
    'preflight passes before catalog manifest loading'
)
Assert-True ($rotationIndex -gt $preflightIndex) (
    'preflight passes before any rotation starts'
)
Assert-True ($source.Contains("Authorization = `"Bearer `$token`"")) (
    'target bearer credential is sent in a header'
)
Assert-True ($source.Contains("'x-goog-api-key' = `$apiKey")) (
    'Gemini credential is sent in a header'
)
Assert-True (-not ($source -match '(?i)[?&](key|api_key|token)=')) (
    'worker source does not put credentials in URL query parameters'
)
Assert-True ($source.Contains(
    "`$geminiMeasurement = if (`$PlaybackMode -eq 'verified')"
)) 'Gemini metadata probe is conditional on verified playback'
Assert-True ($source.Contains(
    "`$runtimeSecretAllowlist = if (`$PlaybackMode -eq 'verified')"
)) 'only verified playback allowlists the Gemini environment key'

foreach ($name in @(
    'ConvertTo-SanitizedMessage',
    'Test-MinimumFreeDiskSpace',
    'Test-InteractiveSessionIdentity',
    'Test-DisplayPreflightValues',
    'Test-ExactVersionMatch',
    'Test-HttpSuccessStatusCode',
    'Test-GeminiModelMetadata',
    'Resolve-PreflightHttpsUri'
)) {
    Import-PureFunction -Name $name
}

Assert-True (
    Test-MinimumFreeDiskSpace `
        -AvailableBytes (10GB) `
        -RequiredGigabytes 10
) 'disk threshold accepts the exact boundary'
Assert-True (-not (
    Test-MinimumFreeDiskSpace `
        -AvailableBytes ((10GB) - 1) `
        -RequiredGigabytes 10
)) 'disk threshold rejects one byte below the boundary'

Assert-True (
    Test-InteractiveSessionIdentity `
        -CurrentSessionId 4 `
        -CurrentUser 'HOST\worker' `
        -ExplorerSessionId 4 `
        -ExplorerUser 'host\WORKER'
) 'interactive identity accepts the same session and user'
Assert-True (-not (
    Test-InteractiveSessionIdentity `
        -CurrentSessionId 4 `
        -CurrentUser 'HOST\worker' `
        -ExplorerSessionId 5 `
        -ExplorerUser 'HOST\worker'
)) 'interactive identity rejects a different Explorer session'

$passingDisplay = @{
    Width = 1920
    Height = 1080
    DpiX = 96
    DpiY = 96
    MinimumWidth = 1920
    MinimumHeight = 1080
    MinimumDpi = 96
    MaximumDpi = 240
}
Assert-True (Test-DisplayPreflightValues @passingDisplay) (
    'display threshold accepts deployed defaults'
)
$passingDisplay.Width = 1919
Assert-True (-not (Test-DisplayPreflightValues @passingDisplay)) (
    'display threshold rejects insufficient width'
)
$passingDisplay.Width = 1920
$passingDisplay.DpiX = 241
Assert-True (-not (Test-DisplayPreflightValues @passingDisplay)) (
    'display threshold rejects an out-of-range DPI'
)

Assert-True (
    Test-ExactVersionMatch -Actual '0.3.5' -Required '0.3.5'
) 'exact Desktop version matches'
Assert-True (-not (
    Test-ExactVersionMatch -Actual '0.3.5.0' -Required '0.3.5'
)) 'Desktop version with an extra component is rejected'
Assert-True (-not (
    Test-ExactVersionMatch -Actual '0.3.5-beta' -Required '0.3.5'
)) 'Desktop prerelease suffix is rejected'

Assert-True (Test-HttpSuccessStatusCode -StatusCode 204) (
    'HTTP success helper accepts 2xx'
)
Assert-True (-not (Test-HttpSuccessStatusCode -StatusCode 302)) (
    'HTTP success helper rejects redirects'
)
$httpsUri = Resolve-PreflightHttpsUri `
    -Value 'https://service.invalid/health' `
    -ProbeName 'Test probe'
Assert-True ($httpsUri.Scheme -eq 'https') 'HTTPS probe URL is accepted'
$queryRejected = $false
try {
    [void](Resolve-PreflightHttpsUri `
        -Value 'https://service.invalid/health?token=not-a-real-token' `
        -ProbeName 'Test probe')
} catch {
    $queryRejected = $true
}
Assert-True $queryRejected 'credential-bearing query URLs are rejected'
$plainHttpRejected = $false
try {
    [void](Resolve-PreflightHttpsUri `
        -Value 'http://service.invalid/health' `
        -ProbeName 'Test probe')
} catch {
    $plainHttpRejected = $true
}
Assert-True $plainHttpRejected 'plain HTTP probe URLs are rejected'

$metadata = [pscustomobject]@{
    name = 'models/gemini-3.5-flash-lite'
    supportedGenerationMethods = @('generateContent', 'countTokens')
}
Assert-True (
    Test-GeminiModelMetadata `
        -Metadata $metadata `
        -RequestedModel 'gemini-3.5-flash-lite'
) 'Gemini metadata accepts the exact capable model'
Assert-True (-not (
    Test-GeminiModelMetadata `
        -Metadata $metadata `
        -RequestedModel 'gemini-3.5-flash'
)) 'Gemini metadata rejects a different model'

$sanitized = ConvertTo-SanitizedMessage -Message (
    "Bearer super-secret`nhttps://service.invalid/health?token=super-secret"
)
Assert-True (-not $sanitized.Contains('super-secret')) (
    'sanitizer removes bearer values and credential-bearing URIs'
)
Assert-True (-not ($sanitized -match '[\r\n]')) (
    'sanitizer emits a single-line diagnostic'
)

Write-Host (
    "windows-synth-24x7 static tests passed ($assertionCount assertions)."
)
