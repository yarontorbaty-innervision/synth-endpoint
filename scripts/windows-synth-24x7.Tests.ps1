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
    'PythonExecutable',
    'TargetAuthProbeUrl',
    'TargetAuthTokenEnvironmentVariable',
    'TargetEnvironment',
    'PlaybackMode',
    'GeminiModel',
    'VerifySampleRate',
    'RotationSeed'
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
Assert-True ($source.Contains("'OPENAI_API_KEY'")) (
    'target authentication reserves the OpenAI provider credential name'
)
Assert-True ($source.Contains(
    '[double]$VerifySampleRate = 0.10'
)) 'legacy launcher defaults verified sampling to ten percent'
Assert-True ($source.Contains('$VerifySampleRate -ne 0.10')) (
    'legacy deterministic playback accepts and ignores the ten-percent default'
)
Assert-True ($source.Contains(
    "'--verify-sample-rate', `$VerifySampleRate.ToString"
)) 'legacy verified playback passes the configured sample rate explicitly'
Assert-True ($source.Contains(
    "[string]`$TargetEnvironment = 'stage'"
)) 'legacy reader defaults to the safe stage target'
Assert-True ($source.Contains('[int]$RotationSeed = 1')) (
    'legacy weighted selection has a deterministic default seed'
)
Assert-True ($source.Contains(
    "algorithmVersion.Equals('3', [System.StringComparison]::Ordinal)"
)) 'legacy reader accepts only catalog algorithm version 3'
Assert-True ($source.Contains('Catalog identity hash mismatch.')) (
    'legacy reader verifies the catalog identity hash'
)
Assert-True (-not $source.Contains('target_environment_allowlist')) (
    'legacy reader requires the explicit v3 target_environments field'
)
Assert-True ($source.Contains('Select-DeterministicWeightedEntry')) (
    'rotation uses deterministic weighted selection'
)
Assert-True ($source.Contains('@($matching | Sort-Object StartTime, Id)[0]')) (
    'Desktop process discovery selects the oldest stable Electron root'
)
Assert-True ($source.Contains('($null -eq $missingSince)')) (
    'Desktop preflight allows only a bounded launcher-to-app PID handoff'
)
Assert-True ($source.Contains('$overallDeadline = $stableSince.AddSeconds($StabilitySeconds + 10)')) (
    'Desktop preflight has a bounded overall stability deadline'
)
Assert-True (-not $source.Contains(
    'Innervision Desktop exited during its process-stability preflight.'
)) 'Desktop preflight no longer fails immediately on a normal PID handoff'
Assert-True (-not $source.Contains('return ,$allowlist.ToArray()')) (
    'catalog allowlist helpers return flat arrays on Windows PowerShell 5.1'
)
Assert-True ($source.Contains(
    '$env:SYNTH_PYTHON_EXECUTABLE = $PythonExecutable'
)) 'generated apps inherit only the prevalidated Synth Python executable'
Assert-True ($source.Contains(
    '-PythonExecutable $resolvedPythonExecutable'
)) 'legacy worker passes the resolved Python runtime into each Synth process'
Assert-True ($source.Contains(
    "Remove-Item -LiteralPath 'Env:SYNTH_PYTHON_EXECUTABLE'"
)) 'temporary Synth Python override is removed after process creation'

foreach ($name in @(
    'ConvertTo-SanitizedMessage',
    'Test-MinimumFreeDiskSpace',
    'Test-InteractiveSessionIdentity',
    'Test-DisplayPreflightValues',
    'Test-ExactVersionMatch',
    'Test-HttpSuccessStatusCode',
    'Test-GeminiModelMetadata',
    'Test-ReservedTargetAuthEnvironmentVariable',
    'Resolve-PreflightHttpsUri',
    'Get-RequiredPropertyValue',
    'Test-SafeCatalogIdentifier',
    'Test-LowercaseSha256',
    'Test-PositiveFiniteNumber',
    'Test-NonNegativeInt32',
    'Get-EntryTargetEnvironments',
    'Get-ManifestTargetEnvironments',
    'Test-ExactTargetEnvironments',
    'Test-TargetEnvironmentAllowed',
    'Get-Utf8Sha256',
    'Get-CatalogIdentitySha256',
    'Get-DeterministicUnitInterval',
    'Select-WeightedEntryAtUnitInterval',
    'Select-DeterministicWeightedEntry',
    'Resolve-CatalogEntries'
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
foreach ($reservedName in @(
    'GEMINI_API_KEY',
    'openai_api_key',
    'AWS_SECRET_ACCESS_KEY',
    'PATH',
    'pythonutf8'
)) {
    Assert-True (
        Test-ReservedTargetAuthEnvironmentVariable -Name $reservedName
    ) "target authentication rejects reserved name $reservedName"
}
Assert-True (-not (
    Test-ReservedTargetAuthEnvironmentVariable -Name 'SYNTH_TARGET_AUTH_TOKEN'
)) 'target authentication accepts its dedicated environment name'

$sanitized = ConvertTo-SanitizedMessage -Message (
    "Bearer super-secret`nhttps://service.invalid/health?token=super-secret"
)
Assert-True (-not $sanitized.Contains('super-secret')) (
    'sanitizer removes bearer values and credential-bearing URIs'
)
Assert-True (-not ($sanitized -match '[\r\n]')) (
    'sanitizer emits a single-line diagnostic'
)

Assert-True (Test-PositiveFiniteNumber -Value 1.0) (
    'positive finite validation accepts a positive weight'
)
foreach ($invalidNumber in @(
    0.0,
    -1.0,
    [double]::NaN,
    [double]::PositiveInfinity,
    '1.0',
    $true
)) {
    Assert-True (-not (Test-PositiveFiniteNumber -Value $invalidNumber)) (
        'positive finite validation rejects invalid JSON-number values'
    )
}

$allowlistEntry = [pscustomobject]@{
    target_environments = @('stage', 'qa')
}
$allowlist = @(Get-EntryTargetEnvironments -Entry $allowlistEntry)
Assert-True ($allowlist.Count -eq 2) 'v3 entry allowlist is read explicitly'
Assert-True (
    Test-TargetEnvironmentAllowed `
        -TargetEnvironments $allowlist `
        -TargetEnvironment 'stage'
) 'entry allowlist accepts its exact stage target'
Assert-True (-not (
    Test-TargetEnvironmentAllowed `
        -TargetEnvironments $allowlist `
        -TargetEnvironment 'Stage'
)) 'entry allowlist comparison is ordinal and case-sensitive'

$missingAllowlistRejected = $false
try {
    [void](Get-EntryTargetEnvironments -Entry ([pscustomobject]@{}))
} catch {
    $missingAllowlistRejected = $true
}
Assert-True $missingAllowlistRejected (
    'entry without explicit target_environments is rejected'
)
$duplicateAllowlistRejected = $false
try {
    [void](Get-EntryTargetEnvironments -Entry ([pscustomobject]@{
        target_environments = @('stage', 'stage')
    }))
} catch {
    $duplicateAllowlistRejected = $true
}
Assert-True $duplicateAllowlistRejected (
    'entry with duplicate target environments is rejected'
)
$manifestAllowlist = @(Get-ManifestTargetEnvironments -Manifest ([pscustomobject]@{
    target_environments = @('stage', 'qa')
}))
Assert-True (
    Test-ExactTargetEnvironments `
        -Actual $allowlist `
        -Expected $manifestAllowlist
) 'entry and manifest allowlists must match exactly'
Assert-True (-not (
    Test-ExactTargetEnvironments `
        -Actual @('qa', 'stage') `
        -Expected $manifestAllowlist
)) 'allowlist order is part of the exact v3 contract'

$jsonWeightOne = ('{"value":1.0}' | ConvertFrom-Json).value
$jsonWeightTwo = ('{"value":2.0}' | ConvertFrom-Json).value
$identityEntry = [pscustomobject]@{
    app_sha256 = ('a' * 64)
    expected_duration_seconds = 12
    id = 'alpha'
    target_environments = @('stage', 'qa')
    # Preserve the platform's production ConvertFrom-Json numeric type and
    # decimal scale in the canonical-hash fixture.
    weight = $jsonWeightOne
    workflow_sha256 = ('b' * 64)
}
$identityManifest = [pscustomobject]@{
    algorithm_version = '3'
    entries = @($identityEntry)
    materialized_apps = $true
    target_environments = @('stage', 'qa')
}
$expectedIdentitySha256 = (
    '82119cb0491aba4bf038985c8f0f4e0b' +
    '70357f74a111cc9221e6aa7241b282ae'
)
Assert-True (
    (Get-CatalogIdentitySha256 -Manifest $identityManifest) -eq (
        $expectedIdentitySha256
    )
) 'catalog identity hash exactly matches Python canonical JSON'
$missingManifestAllowlistRejected = $false
try {
    [void](Get-CatalogIdentitySha256 -Manifest ([pscustomobject]@{
        algorithm_version = '3'
        entries = @($identityEntry)
        materialized_apps = $true
        target_environment_allowlist = @('stage', 'qa')
    }))
} catch {
    $missingManifestAllowlistRejected = $true
}
Assert-True $missingManifestAllowlistRejected (
    'catalog identity requires the exact v3 target_environments field'
)
$identityEntry.weight = $jsonWeightTwo
Assert-True (
    (Get-CatalogIdentitySha256 -Manifest $identityManifest) -ne (
        $expectedIdentitySha256
    )
) 'catalog identity binds entry scheduling weight'
$identityEntry.weight = $jsonWeightOne
$identityEntry.target_environments = @('qa', 'stage')
$identityManifest.target_environments = @('qa', 'stage')
Assert-True (
    (Get-CatalogIdentitySha256 -Manifest $identityManifest) -ne (
        $expectedIdentitySha256
    )
) 'catalog identity binds the manifest target environment allowlist'
$identityEntry.target_environments = @('stage', 'qa')
$identityManifest.target_environments = @('stage')
$mismatchedAllowlistRejected = $false
try {
    [void](Get-CatalogIdentitySha256 -Manifest $identityManifest)
} catch {
    $mismatchedAllowlistRejected = $true
}
Assert-True $mismatchedAllowlistRejected (
    'catalog identity rejects entry and manifest allowlist mismatch'
)
$identityManifest.target_environments = @('stage', 'qa')
$identityManifest.algorithm_version = '2'
$oldAlgorithmRejected = $false
try {
    [void](Get-CatalogIdentitySha256 -Manifest $identityManifest)
} catch {
    $oldAlgorithmRejected = $true
}
Assert-True $oldAlgorithmRejected 'catalog identity rejects old algorithm versions'
$identityManifest.algorithm_version = '3'

$runtimeEntry = [pscustomobject]@{
    app_path = 'apps/alpha'
    app_sha256 = ('a' * 64)
    expected_duration_seconds = 12
    id = 'alpha'
    index = 0
    name = 'Alpha'
    target_environments = @('stage')
    weight = 1.0
    workflow_path = 'workflows/alpha.json'
    workflow_sha256 = ('b' * 64)
}
$runtimeManifest = [pscustomobject]@{
    algorithm_version = '3'
    catalog_format = 'innervision-static-variation-catalog/v1'
    catalog_sha256 = ''
    count = 1
    entries = @($runtimeEntry)
    materialized_apps = $true
    target_environments = @('stage')
}
$runtimeManifest.catalog_sha256 = Get-CatalogIdentitySha256 `
    -Manifest $runtimeManifest
$disallowedTargetRejected = $false
try {
    [void](Resolve-CatalogEntries `
        -Manifest $runtimeManifest `
        -ResolvedCatalogRoot 'C:\catalog' `
        -ValidateHashes $false `
        -TargetEnvironment 'prod')
} catch {
    $disallowedTargetRejected = (
        $_.Exception.Message -match 'does not allow.*target environment'
    )
}
Assert-True $disallowedTargetRejected (
    'reader rejects the whole catalog when the manifest omits the active target'
)

$weightedEntries = @(
    [pscustomobject]@{ id = 'light'; weight = 1.0 },
    [pscustomobject]@{ id = 'heavy'; weight = 3.0 }
)
Assert-True (
    (
        Select-WeightedEntryAtUnitInterval `
            -Entries $weightedEntries `
            -UnitInterval 0.249999
    ).id -eq 'light'
) 'weighted selection maps the first quarter to weight one'
Assert-True (
    (
        Select-WeightedEntryAtUnitInterval `
            -Entries $weightedEntries `
            -UnitInterval 0.25
    ).id -eq 'heavy'
) 'weighted selection maps the remaining range to weight three'
$firstDeterministicSelection = Select-DeterministicWeightedEntry `
    -Entries $weightedEntries `
    -RecentIds @() `
    -Seed 17 `
    -RotationCounter 4 `
    -RecentHistoryCount 1
$secondDeterministicSelection = Select-DeterministicWeightedEntry `
    -Entries $weightedEntries `
    -RecentIds @() `
    -Seed 17 `
    -RotationCounter 4 `
    -RecentHistoryCount 1
Assert-True (
    $firstDeterministicSelection.id -eq $secondDeterministicSelection.id
) 'weighted selection is deterministic for seed and rotation'
$historySelection = Select-DeterministicWeightedEntry `
    -Entries $weightedEntries `
    -RecentIds @('heavy') `
    -Seed 17 `
    -RotationCounter 4 `
    -RecentHistoryCount 1
Assert-True ($historySelection.id -eq 'light') (
    'weighted selection retains recent-ID exclusion'
)

Write-Host (
    "windows-synth-24x7 static tests passed ($assertionCount assertions)."
)
