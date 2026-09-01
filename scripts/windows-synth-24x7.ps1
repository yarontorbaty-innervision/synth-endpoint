[CmdletBinding()]
param(
    [string]$CatalogRoot = 'C:\qa\synth-catalog',
    [string]$ManifestPath = '',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$TargetEnvironment = 'stage',
    [string]$ElectronExe = $env:SYNTH_ELECTRON_EXE,
    [string]$PythonExecutable = '',
    [string]$OutputRoot = '',
    [string]$DesktopExe = (
        Join-Path $env:LOCALAPPDATA (
            'InnervisionDesktop\app-0.3.5\Innervision Desktop.exe'
        )
    ),
    [string]$RequiredDesktopVersion = '0.3.5',
    [ValidateRange(0.1, 1024.0)]
    [double]$MinimumFreeDiskGB = 10.0,
    [ValidateRange(640, 16384)]
    [int]$MinimumPrimaryDisplayWidth = 1920,
    [ValidateRange(480, 16384)]
    [int]$MinimumPrimaryDisplayHeight = 1080,
    [ValidateRange(48, 480)]
    [int]$MinimumDisplayDpi = 96,
    [ValidateRange(48, 480)]
    [int]$MaximumDisplayDpi = 240,
    [ValidateRange(1, 300)]
    [int]$DesktopStabilitySeconds = 10,
    [ValidateRange(1, 120)]
    [int]$PreflightHttpTimeoutSeconds = 15,
    [string]$TargetAuthProbeUrl = '',
    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]*$')]
    [string]$TargetAuthTokenEnvironmentVariable = 'SYNTH_TARGET_AUTH_TOKEN',
    [ValidateSet('deterministic', 'verified')]
    [string]$PlaybackMode = 'deterministic',
    [string]$GeminiModel = '',
    [ValidateRange(0.0, 1.0)]
    [double]$VerifySampleRate = 0.10,
    [ValidateRange(5, 10)]
    [int]$MinRotationMinutes = 5,
    [ValidateRange(5, 10)]
    [int]$MaxRotationMinutes = 10,
    [ValidateRange(0, 2147483647)]
    [int]$RotationSeed = 1,
    [ValidateRange(1, 100)]
    [int]$RecentHistoryCount = 12,
    [ValidateRange(0.001, 0.10)]
    [double]$DistractionFrequency = 0.03,
    [ValidateRange(0.1, 10.0)]
    [double]$PlaybackSpeed = 1.0,
    [ValidateRange(5, 300)]
    [int]$HeartbeatSeconds = 15,
    [ValidateRange(1, 365)]
    [int]$RetentionDays = 7,
    [ValidateRange(0.1, 1024.0)]
    [double]$MaxOutputGB = 20.0,
    [ValidateRange(1, 1440)]
    [int]$PruneIntervalMinutes = 15,
    [ValidateRange(1, 1024)]
    [int]$MetadataLogMaxMB = 32,
    [string]$StopMarker = '',
    [switch]$SkipHashValidation
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$script:DiagnosticSecretEnvironmentVariables = @()

function Get-UtcTimestamp {
    return [datetime]::UtcNow.ToString('o')
}

function Write-JsonLine {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [object]$Value
    )

    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $json = $Value | ConvertTo-Json -Compress -Depth 16
    $utf8 = New-Object System.Text.UTF8Encoding -ArgumentList $false
    [System.IO.File]::AppendAllText(
        $Path,
        $json + [Environment]::NewLine,
        $utf8
    )
}

function Write-State {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Event,
        [hashtable]$Data = @{}
    )

    $record = [ordered]@{
        timestamp = (Get-UtcTimestamp)
        event = $Event
    }
    foreach ($key in $Data.Keys) {
        $record[$key] = $Data[$key]
    }
    Write-JsonLine -Path $script:StatePath -Value $record
}

function ConvertTo-SanitizedMessage {
    param(
        [AllowEmptyString()]
        [string]$Message,
        [string[]]$SecretEnvironmentVariables = @()
    )

    if ([string]::IsNullOrWhiteSpace($Message)) {
        return 'Operation failed without a diagnostic message.'
    }

    $sanitized = $Message
    foreach ($name in $SecretEnvironmentVariables) {
        if ([string]::IsNullOrWhiteSpace($name)) {
            continue
        }
        $secret = [Environment]::GetEnvironmentVariable($name, 'Process')
        if (-not [string]::IsNullOrEmpty($secret)) {
            $sanitized = $sanitized.Replace($secret, '[REDACTED]')
        }
    }
    $sanitized = [regex]::Replace(
        $sanitized,
        '(?i)\b(Bearer|Basic)\s+[^\s,;]+',
        '$1 [REDACTED]'
    )
    $sanitized = [regex]::Replace(
        $sanitized,
        '(?i)\bhttps?://[^\s''"<>]+',
        '[REDACTED_URI]'
    )
    $sanitized = [regex]::Replace($sanitized, '[\x00-\x08\x0B\x0C\x0E-\x1F]', '')
    $sanitized = ($sanitized -replace '[\r\n]+', ' ').Trim()
    if ($sanitized.Length -gt 512) {
        $sanitized = $sanitized.Substring(0, 512)
    }
    return $sanitized
}

function Test-MinimumFreeDiskSpace {
    param(
        [long]$AvailableBytes,
        [double]$RequiredGigabytes
    )

    if ($AvailableBytes -lt 0 -or $RequiredGigabytes -le 0) {
        return $false
    }
    return $AvailableBytes -ge ([long]($RequiredGigabytes * 1GB))
}

function Test-InteractiveSessionIdentity {
    param(
        [int]$CurrentSessionId,
        [string]$CurrentUser,
        [int]$ExplorerSessionId,
        [string]$ExplorerUser
    )

    if (
        $CurrentSessionId -le 0 -or
        [string]::IsNullOrWhiteSpace($CurrentUser) -or
        [string]::IsNullOrWhiteSpace($ExplorerUser)
    ) {
        return $false
    }
    return (
        $CurrentSessionId -eq $ExplorerSessionId -and
        $CurrentUser.Equals(
            $ExplorerUser,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
}

function Test-DisplayPreflightValues {
    param(
        [int]$Width,
        [int]$Height,
        [int]$DpiX,
        [int]$DpiY,
        [int]$MinimumWidth,
        [int]$MinimumHeight,
        [int]$MinimumDpi,
        [int]$MaximumDpi
    )

    if (
        $Width -lt $MinimumWidth -or
        $Height -lt $MinimumHeight -or
        $DpiX -lt $MinimumDpi -or
        $DpiX -gt $MaximumDpi -or
        $DpiY -lt $MinimumDpi -or
        $DpiY -gt $MaximumDpi
    ) {
        return $false
    }
    return [math]::Abs($DpiX - $DpiY) -le 1
}

function Test-ExactVersionMatch {
    param(
        [string]$Actual,
        [string]$Required
    )

    if (
        [string]::IsNullOrWhiteSpace($Actual) -or
        [string]::IsNullOrWhiteSpace($Required)
    ) {
        return $false
    }
    return $Actual.Trim().Equals(
        $Required.Trim(),
        [System.StringComparison]::OrdinalIgnoreCase
    )
}

function Test-HttpSuccessStatusCode {
    param([int]$StatusCode)

    return $StatusCode -ge 200 -and $StatusCode -le 299
}

function Test-GeminiModelMetadata {
    param(
        [object]$Metadata,
        [string]$RequestedModel
    )

    if (
        $null -eq $Metadata -or
        [string]::IsNullOrWhiteSpace($RequestedModel)
    ) {
        return $false
    }
    $nameProperty = $Metadata.PSObject.Properties['name']
    $methodsProperty = $Metadata.PSObject.Properties['supportedGenerationMethods']
    if ($null -eq $nameProperty -or $null -eq $methodsProperty) {
        return $false
    }
    if (
        -not ([string]$nameProperty.Value).Equals(
            "models/$RequestedModel",
            [System.StringComparison]::Ordinal
        )
    ) {
        return $false
    }
    return @($methodsProperty.Value) -contains 'generateContent'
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

function Get-SensitiveEnvironmentVariables {
    param(
        [string[]]$AllowedNames = @(),
        [string[]]$AdditionalSensitiveNames = @()
    )

    $allowed = @{}
    foreach ($name in $AllowedNames) {
        if (-not [string]::IsNullOrWhiteSpace($name)) {
            $allowed[$name] = $true
        }
    }
    $additional = @{}
    foreach ($name in $AdditionalSensitiveNames) {
        if (-not [string]::IsNullOrWhiteSpace($name)) {
            $additional[$name] = $true
        }
    }

    return @(
        Get-ChildItem Env: |
            Where-Object {
                -not $allowed.ContainsKey($_.Name) -and
                (
                    $additional.ContainsKey($_.Name) -or
                    $_.Name -match (
                        '(?i)(api.?key|auth|credential|password|secret|token)'
                    )
                )
            }
    )
}

function Suspend-SensitiveEnvironment {
    param(
        [string[]]$AllowedNames = @(),
        [string[]]$AdditionalSensitiveNames = @()
    )

    $savedVariables = @{}
    foreach ($variable in @(
        Get-SensitiveEnvironmentVariables `
            -AllowedNames $AllowedNames `
            -AdditionalSensitiveNames $AdditionalSensitiveNames
    )) {
        $savedVariables[$variable.Name] = $variable.Value
        Remove-Item -LiteralPath ("Env:{0}" -f $variable.Name) `
            -ErrorAction SilentlyContinue
    }
    return $savedVariables
}

function Restore-SensitiveEnvironment {
    param([hashtable]$SavedVariables)

    foreach ($name in $SavedVariables.Keys) {
        Set-Item -LiteralPath ("Env:{0}" -f $name) -Value $SavedVariables[$name]
    }
}

function Test-ProcessAlive {
    param([System.Diagnostics.Process]$Process)

    if ($null -eq $Process) {
        return $false
    }
    try {
        return -not $Process.HasExited
    } catch {
        return $false
    }
}

function Get-ProcessExitCode {
    param([System.Diagnostics.Process]$Process)

    if ($null -eq $Process) {
        return $null
    }
    try {
        if ($Process.HasExited) {
            return $Process.ExitCode
        }
    } catch {
        return $null
    }
    return $null
}

function Get-FreeDiskMeasurement {
    param(
        [string]$Path,
        [double]$RequiredGigabytes
    )

    $root = [System.IO.Path]::GetPathRoot($Path)
    if ([string]::IsNullOrWhiteSpace($root)) {
        throw 'The output path does not resolve to a measurable disk root.'
    }
    try {
        $drive = New-Object System.IO.DriveInfo -ArgumentList $root
        if (-not $drive.IsReady) {
            throw 'not_ready'
        }
        $availableBytes = [long]$drive.AvailableFreeSpace
    } catch {
        throw 'Free disk space could not be measured for the output volume.'
    }
    if (-not (
        Test-MinimumFreeDiskSpace `
            -AvailableBytes $availableBytes `
            -RequiredGigabytes $RequiredGigabytes
    )) {
        $availableGigabytes = [math]::Round($availableBytes / 1GB, 3)
        throw (
            "Output volume has $availableGigabytes GiB free; " +
            "$RequiredGigabytes GiB is required."
        )
    }
    return [pscustomobject]@{
        availableBytes = $availableBytes
        availableGigabytes = [math]::Round($availableBytes / 1GB, 3)
        requiredGigabytes = $RequiredGigabytes
    }
}

function Get-InteractiveExplorerMeasurement {
    $currentProcess = [System.Diagnostics.Process]::GetCurrentProcess()
    $currentSessionId = [int]$currentProcess.SessionId
    $currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    if ($currentSessionId -le 0) {
        throw (
            'The worker is running in Session 0. Run it from the interactive ' +
            'auto-logon user session.'
        )
    }

    foreach ($processInfo in @(
        Get-CimInstance Win32_Process -Filter "Name = 'explorer.exe'" `
            -ErrorAction SilentlyContinue
    )) {
        if ([int]$processInfo.SessionId -ne $currentSessionId) {
            continue
        }
        try {
            $owner = Invoke-CimMethod `
                -InputObject $processInfo `
                -MethodName GetOwner `
                -ErrorAction Stop
        } catch {
            continue
        }
        if ([int]$owner.ReturnValue -ne 0) {
            continue
        }
        $ownerName = if ([string]::IsNullOrWhiteSpace([string]$owner.Domain)) {
            [string]$owner.User
        } else {
            '{0}\{1}' -f $owner.Domain, $owner.User
        }
        if (
            Test-InteractiveSessionIdentity `
                -CurrentSessionId $currentSessionId `
                -CurrentUser $currentUser `
                -ExplorerSessionId ([int]$processInfo.SessionId) `
                -ExplorerUser $ownerName
        ) {
            return [pscustomobject]@{
                sessionId = $currentSessionId
                explorerProcessId = [int]$processInfo.ProcessId
            }
        }
    }
    throw (
        'No Windows Explorer process owned by the current user exists in the ' +
        'current interactive session.'
    )
}

function Get-PrimaryDisplayMeasurement {
    if ($null -eq ('SynthEndpoint.NativeDisplay' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

namespace SynthEndpoint
{
    public static class NativeDisplay
    {
        [DllImport("user32.dll")]
        public static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        public static extern int GetSystemMetrics(int index);

        [DllImport("user32.dll")]
        public static extern IntPtr GetDC(IntPtr windowHandle);

        [DllImport("user32.dll")]
        public static extern int ReleaseDC(IntPtr windowHandle, IntPtr deviceContext);

        [DllImport("gdi32.dll")]
        public static extern int GetDeviceCaps(IntPtr deviceContext, int index);
    }
}
'@
    }

    try {
        [void][SynthEndpoint.NativeDisplay]::SetProcessDPIAware()
        $width = [SynthEndpoint.NativeDisplay]::GetSystemMetrics(0)
        $height = [SynthEndpoint.NativeDisplay]::GetSystemMetrics(1)
        $deviceContext = [SynthEndpoint.NativeDisplay]::GetDC([IntPtr]::Zero)
        if ($deviceContext -eq [IntPtr]::Zero) {
            throw 'device_context_unavailable'
        }
        try {
            $dpiX = [SynthEndpoint.NativeDisplay]::GetDeviceCaps($deviceContext, 88)
            $dpiY = [SynthEndpoint.NativeDisplay]::GetDeviceCaps($deviceContext, 90)
        } finally {
            [void][SynthEndpoint.NativeDisplay]::ReleaseDC(
                [IntPtr]::Zero,
                $deviceContext
            )
        }
    } catch {
        throw 'Primary display dimensions and DPI could not be measured.'
    }

    if (-not (
        Test-DisplayPreflightValues `
            -Width $width `
            -Height $height `
            -DpiX $dpiX `
            -DpiY $dpiY `
            -MinimumWidth $MinimumPrimaryDisplayWidth `
            -MinimumHeight $MinimumPrimaryDisplayHeight `
            -MinimumDpi $MinimumDisplayDpi `
            -MaximumDpi $MaximumDisplayDpi
    )) {
        throw (
            "Primary display is ${width}x${height} at ${dpiX}x${dpiY} DPI; " +
            "minimum ${MinimumPrimaryDisplayWidth}x${MinimumPrimaryDisplayHeight} " +
            "and DPI range $MinimumDisplayDpi-$MaximumDisplayDpi are required."
        )
    }
    return [pscustomobject]@{
        width = $width
        height = $height
        dpiX = $dpiX
        dpiY = $dpiY
    }
}

function Resolve-PreflightHttpsUri {
    param(
        [string]$Value,
        [string]$ProbeName
    )

    $uri = $null
    if (-not [System.Uri]::TryCreate(
        $Value,
        [System.UriKind]::Absolute,
        [ref]$uri
    )) {
        throw "$ProbeName URL must be an absolute HTTPS URL."
    }
    if (-not $uri.Scheme.Equals('https', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "$ProbeName URL must use HTTPS."
    }
    if (
        -not [string]::IsNullOrEmpty($uri.UserInfo) -or
        -not [string]::IsNullOrEmpty($uri.Query) -or
        -not [string]::IsNullOrEmpty($uri.Fragment)
    ) {
        throw (
            "$ProbeName URL must not contain user info, a query string, or a " +
            'fragment. Credentials are supplied only through headers.'
        )
    }
    return $uri
}

function Invoke-HttpGetProbe {
    param(
        [System.Uri]$Uri,
        [hashtable]$Headers,
        [int]$TimeoutSeconds,
        [string]$ProbeName,
        [switch]$ReadBody
    )

    Add-Type -AssemblyName System.Net.Http
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $client = New-Object System.Net.Http.HttpClient -ArgumentList $handler
    $client.Timeout = [TimeSpan]::FromSeconds($TimeoutSeconds)
    $request = New-Object System.Net.Http.HttpRequestMessage -ArgumentList @(
        [System.Net.Http.HttpMethod]::Get,
        $Uri
    )
    $response = $null
    try {
        foreach ($name in $Headers.Keys) {
            if (-not $request.Headers.TryAddWithoutValidation(
                [string]$name,
                [string]$Headers[$name]
            )) {
                throw "$ProbeName request headers could not be configured."
            }
        }
        try {
            $response = $client.SendAsync($request).GetAwaiter().GetResult()
        } catch {
            throw "$ProbeName transport request failed."
        }
        $statusCode = [int]$response.StatusCode
        if (-not (Test-HttpSuccessStatusCode -StatusCode $statusCode)) {
            throw "$ProbeName returned HTTP status $statusCode."
        }
        $body = ''
        if ($ReadBody.IsPresent -and $null -ne $response.Content) {
            try {
                $body = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            } catch {
                throw "$ProbeName response body could not be read."
            }
        }
        return [pscustomobject]@{
            statusCode = $statusCode
            body = $body
        }
    } finally {
        if ($null -ne $response) {
            $response.Dispose()
        }
        $request.Dispose()
        $client.Dispose()
        $handler.Dispose()
    }
}

function Invoke-TargetAuthPreflight {
    param(
        [string]$ProbeUrl,
        [string]$CredentialEnvironmentVariable,
        [int]$TimeoutSeconds
    )

    if ([string]::IsNullOrWhiteSpace($ProbeUrl)) {
        return [pscustomobject]@{
            enabled = $false
            statusCode = $null
        }
    }
    $uri = Resolve-PreflightHttpsUri `
        -Value $ProbeUrl `
        -ProbeName 'Target authentication preflight'
    $token = [Environment]::GetEnvironmentVariable(
        $CredentialEnvironmentVariable,
        'Process'
    )
    if ([string]::IsNullOrWhiteSpace($token)) {
        throw (
            'Target authentication preflight credential is not configured in ' +
            'the named environment variable.'
        )
    }
    try {
        $result = Invoke-HttpGetProbe `
            -Uri $uri `
            -Headers @{
                Accept = 'application/json'
                Authorization = "Bearer $token"
            } `
            -TimeoutSeconds $TimeoutSeconds `
            -ProbeName 'Target authentication preflight'
        return [pscustomobject]@{
            enabled = $true
            statusCode = $result.statusCode
        }
    } finally {
        $token = $null
    }
}

function Invoke-GeminiModelPreflight {
    param(
        [string]$Model,
        [int]$TimeoutSeconds
    )

    $apiKey = [Environment]::GetEnvironmentVariable('GEMINI_API_KEY', 'Process')
    if ([string]::IsNullOrWhiteSpace($apiKey)) {
        throw (
            'Verified playback requires GEMINI_API_KEY in the process ' +
            'environment.'
        )
    }
    $escapedModel = [System.Uri]::EscapeDataString($Model)
    $uri = Resolve-PreflightHttpsUri `
        -Value "https://generativelanguage.googleapis.com/v1beta/models/$escapedModel" `
        -ProbeName 'Gemini model metadata preflight'
    try {
        $result = Invoke-HttpGetProbe `
            -Uri $uri `
            -Headers @{
                Accept = 'application/json'
                'x-goog-api-key' = $apiKey
            } `
            -TimeoutSeconds $TimeoutSeconds `
            -ProbeName 'Gemini model metadata preflight' `
            -ReadBody
        try {
            $metadata = $result.body | ConvertFrom-Json
        } catch {
            throw 'Gemini model metadata preflight returned invalid JSON.'
        }
        if (-not (
            Test-GeminiModelMetadata `
                -Metadata $metadata `
                -RequestedModel $Model
        )) {
            throw (
                'Gemini model metadata did not exactly match the requested ' +
                'model with generateContent support.'
            )
        }
        return [pscustomobject]@{
            enabled = $true
            statusCode = $result.statusCode
            model = $Model
            supportsGenerateContent = $true
        }
    } finally {
        $apiKey = $null
    }
}

function ConvertTo-ProcessArgument {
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

function Start-SynthProcess {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [Parameter(Mandatory = $true)]
        [string]$WorkingDirectory,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,
        [Parameter(Mandatory = $true)]
        [string]$StandardOutputPath,
        [Parameter(Mandatory = $true)]
        [string]$StandardErrorPath,
        [string]$PythonExecutable = '',
        [string[]]$AllowedSensitiveEnvironmentVariables = @(),
        [string[]]$AdditionalSensitiveEnvironmentVariables = @()
    )

    $argumentLine = (
        $Arguments |
            ForEach-Object { ConvertTo-ProcessArgument -Value ([string]$_) }
    ) -join ' '

    # Remove inherited credentials before spawning. Verified playback receives
    # only its explicit allowlisted provider key; deterministic playback
    # receives none.
    $savedVariables = Suspend-SensitiveEnvironment `
        -AllowedNames $AllowedSensitiveEnvironmentVariables `
        -AdditionalSensitiveNames $AdditionalSensitiveEnvironmentVariables
    $hadPythonOverride = Test-Path -LiteralPath 'Env:SYNTH_PYTHON_EXECUTABLE'
    $previousPythonOverride = $env:SYNTH_PYTHON_EXECUTABLE

    try {
        if (-not [string]::IsNullOrWhiteSpace($PythonExecutable)) {
            $env:SYNTH_PYTHON_EXECUTABLE = $PythonExecutable
        }
        return Start-Process `
            -FilePath $FilePath `
            -ArgumentList $argumentLine `
            -WorkingDirectory $WorkingDirectory `
            -PassThru `
            -RedirectStandardOutput $StandardOutputPath `
            -RedirectStandardError $StandardErrorPath
    } finally {
        if ($hadPythonOverride) {
            $env:SYNTH_PYTHON_EXECUTABLE = $previousPythonOverride
        } else {
            Remove-Item -LiteralPath 'Env:SYNTH_PYTHON_EXECUTABLE' -ErrorAction SilentlyContinue
        }
        Restore-SensitiveEnvironment -SavedVariables $savedVariables
    }
}

function Get-DescendantProcessIds {
    param([int]$RootProcessId)

    $processes = @(
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    )
    $pending = New-Object System.Collections.Queue
    $pending.Enqueue($RootProcessId)
    $descendants = New-Object System.Collections.ArrayList
    $seen = @{}
    $seen[$RootProcessId] = $true
    while ($pending.Count -gt 0) {
        $parentId = [int]$pending.Dequeue()
        foreach ($process in $processes) {
            if ([int]$process.ParentProcessId -eq $parentId) {
                $childId = [int]$process.ProcessId
                if ($seen.ContainsKey($childId)) {
                    continue
                }
                $seen[$childId] = $true
                [void]$descendants.Add($childId)
                $pending.Enqueue($childId)
            }
        }
    }
    return @($descendants)
}

function Stop-ProcessTree {
    param([System.Diagnostics.Process]$Process)

    if ($null -eq $Process) {
        return
    }
    $rootProcessId = $Process.Id
    $descendants = @(Get-DescendantProcessIds -RootProcessId $rootProcessId)
    try {
        & taskkill.exe /PID $rootProcessId /T /F 2>$null | Out-Null
    } catch {
        # The root may already have exited; descendants are handled below.
    }
    [array]::Reverse($descendants)
    foreach ($processId in $descendants) {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }
    Stop-Process -Id $rootProcessId -Force -ErrorAction SilentlyContinue
}

function Test-OrchestratorProcessPresent {
    param([System.Diagnostics.Process]$SynthProcess)

    if (-not (Test-ProcessAlive -Process $SynthProcess)) {
        return $false
    }
    $descendantIds = @(
        Get-DescendantProcessIds -RootProcessId $SynthProcess.Id
    )
    if ($descendantIds.Count -eq 0) {
        return $false
    }
    $descendantSet = @{}
    foreach ($processId in $descendantIds) {
        $descendantSet[[int]$processId] = $true
    }
    foreach ($processInfo in @(
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    )) {
        if (-not $descendantSet.ContainsKey([int]$processInfo.ProcessId)) {
            continue
        }
        if (
            $processInfo.Name -match '(?i)^orchestrator(\.exe)?$' -or
            (
                $processInfo.CommandLine -and
                $processInfo.CommandLine -match '(?i)orchestrator_bundle\.py'
            )
        ) {
            return $true
        }
    }
    return $false
}

function Test-OrchestratorExitLogged {
    param([string]$StandardOutputPath)

    if (
        [string]::IsNullOrWhiteSpace($StandardOutputPath) -or
        -not (Test-Path -LiteralPath $StandardOutputPath -PathType Leaf)
    ) {
        return $false
    }
    try {
        return [bool](
            Select-String `
                -LiteralPath $StandardOutputPath `
                -Pattern @(
                    '[Orchestrator] exited with code',
                    '[Orchestrator spawn error]'
                ) `
                -SimpleMatch `
                -Quiet
        )
    } catch {
        return $false
    }
}

function Resolve-ElectronExecutable {
    param(
        [string]$RequestedPath,
        [string]$ResolvedCatalogRoot
    )

    $candidates = New-Object System.Collections.ArrayList
    if (-not [string]::IsNullOrWhiteSpace($RequestedPath)) {
        [void]$candidates.Add($RequestedPath)
    }
    [void]$candidates.Add((Join-Path $ResolvedCatalogRoot 'electron\electron.exe'))
    [void]$candidates.Add(
        (Join-Path $PSScriptRoot '..\generator\node_modules\electron\dist\electron.exe')
    )
    [void]$candidates.Add(
        (Join-Path $PSScriptRoot '..\node_modules\electron\dist\electron.exe')
    )

    $command = Get-Command electron.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        [void]$candidates.Add($command.Source)
    }

    foreach ($candidate in $candidates) {
        if ([string]::IsNullOrWhiteSpace([string]$candidate)) {
            continue
        }
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw (
        'A shared Electron executable was not found. Pass -ElectronExe or set ' +
        'SYNTH_ELECTRON_EXE.'
    )
}

function Assert-DesktopExecutable {
    param(
        [string]$Path,
        [string]$RequiredVersion
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Innervision Desktop executable was not found at $Path."
    }
    $versionInfo = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($Path)
    $productMatches = Test-ExactVersionMatch `
        -Actual $versionInfo.ProductVersion `
        -Required $RequiredVersion
    $fileMatches = Test-ExactVersionMatch `
        -Actual $versionInfo.FileVersion `
        -Required $RequiredVersion
    if (-not $productMatches -and -not $fileMatches) {
        throw (
            "Innervision Desktop $RequiredVersion is required; executable metadata reports " +
            "product=$($versionInfo.ProductVersion), file=$($versionInfo.FileVersion)."
        )
    }
    return [pscustomobject]@{
        requiredVersion = $RequiredVersion
        productVersion = [string]$versionInfo.ProductVersion
        fileVersion = [string]$versionInfo.FileVersion
        matchingMetadata = if ($productMatches) {
            'product'
        } else {
            'file'
        }
    }
}

function Find-DesktopProcess {
    param(
        [string]$Path,
        [int]$SessionId
    )

    $processName = [System.IO.Path]::GetFileNameWithoutExtension($Path)
    $matching = New-Object System.Collections.ArrayList
    foreach ($process in @(Get-Process -Name $processName -ErrorAction SilentlyContinue)) {
        try {
            if (
                -not $process.HasExited -and
                $process.SessionId -eq $SessionId -and
                $process.Path -and
                $process.Path.Equals(
                    $Path,
                    [System.StringComparison]::OrdinalIgnoreCase
                )
            ) {
                [void]$matching.Add($process)
            }
        } catch {
            continue
        }
    }
    if ($matching.Count -eq 0) {
        return $null
    }
    # Electron helpers share the product executable. The oldest live process
    # is the stable application root; choosing an arbitrary helper can make a
    # normal helper exit look like the Desktop app crashed.
    return @($matching | Sort-Object StartTime, Id)[0]
}

function Start-DesktopProcess {
    param(
        [string]$Path,
        [string[]]$AdditionalSensitiveEnvironmentVariables = @()
    )

    $savedVariables = Suspend-SensitiveEnvironment `
        -AdditionalSensitiveNames $AdditionalSensitiveEnvironmentVariables
    try {
        return Start-Process `
            -FilePath $Path `
            -WorkingDirectory (Split-Path -Parent $Path) `
            -PassThru
    } finally {
        Restore-SensitiveEnvironment -SavedVariables $savedVariables
    }
}

function Ensure-DesktopProcess {
    param(
        [System.Diagnostics.Process]$TrackedProcess,
        [string]$Path,
        [int]$SessionId,
        [string[]]$AdditionalSensitiveEnvironmentVariables = @()
    )

    if (Test-ProcessAlive -Process $TrackedProcess) {
        try {
            if ($TrackedProcess.SessionId -eq $SessionId) {
                return $TrackedProcess
            }
        } catch {
            # Re-resolve the process by exact path and session below.
        }
    }
    $existing = Find-DesktopProcess -Path $Path -SessionId $SessionId
    if ($null -ne $existing) {
        return $existing
    }
    return Start-DesktopProcess `
        -Path $Path `
        -AdditionalSensitiveEnvironmentVariables (
            $AdditionalSensitiveEnvironmentVariables
        )
}

function Invoke-DesktopHealthPreflight {
    param(
        [string]$Path,
        [int]$SessionId,
        [int]$StabilitySeconds,
        [string[]]$AdditionalSensitiveEnvironmentVariables = @()
    )

    $existing = Find-DesktopProcess -Path $Path -SessionId $SessionId
    $startedByPreflight = $null -eq $existing
    try {
        $process = Ensure-DesktopProcess `
            -TrackedProcess $existing `
            -Path $Path `
            -SessionId $SessionId `
            -AdditionalSensitiveEnvironmentVariables (
                $AdditionalSensitiveEnvironmentVariables
            )
    } catch {
        throw 'Innervision Desktop could not be launched for its health preflight.'
    }

    $stableSince = [datetime]::UtcNow
    $missingSince = $null
    $overallDeadline = $stableSince.AddSeconds($StabilitySeconds + 10)
    while ([datetime]::UtcNow -lt $overallDeadline) {
        if (-not (Test-ProcessAlive -Process $process)) {
            if ($null -eq $missingSince) {
                $missingSince = [datetime]::UtcNow
            }
            $replacement = Find-DesktopProcess -Path $Path -SessionId $SessionId
            if (Test-ProcessAlive -Process $replacement) {
                $process = $replacement
                $stableSince = [datetime]::UtcNow
                $missingSince = $null
            } elseif (([datetime]::UtcNow - $missingSince).TotalSeconds -ge 5) {
                throw (
                    'Innervision Desktop did not complete its bounded ' +
                    'launcher-to-app process handoff.'
                )
            } else {
                Start-Sleep -Milliseconds 250
                continue
            }
        }
        try {
            if ($process.SessionId -ne $SessionId) {
                throw 'session_mismatch'
            }
        } catch {
            throw (
                'Innervision Desktop is not healthy in the worker interactive ' +
                'session.'
            )
        }
        if (([datetime]::UtcNow - $stableSince).TotalSeconds -ge $StabilitySeconds) {
            return [pscustomobject]@{
                process = $process
                processId = $process.Id
                startedByPreflight = $startedByPreflight
                stabilitySeconds = $StabilitySeconds
            }
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'Innervision Desktop did not remain stable before the preflight deadline.'
}

function Convert-HexToBytes {
    param([string]$Hex)

    if ($Hex.Length % 2 -ne 0) {
        throw 'Hex string has an odd length.'
    }
    $bytes = New-Object byte[] -ArgumentList ([int]($Hex.Length / 2))
    for ($index = 0; $index -lt $bytes.Length; $index += 1) {
        $bytes[$index] = [Convert]::ToByte($Hex.Substring($index * 2, 2), 16)
    }
    return ,$bytes
}

function Get-TreeSha256 {
    param([string]$Path)

    $resolvedRoot = (Resolve-Path -LiteralPath $Path).Path.TrimEnd('\')
    $rootUri = [System.Uri]($resolvedRoot + '\')
    $filesByRelativePath = @{}
    foreach ($file in Get-ChildItem -LiteralPath $resolvedRoot -File -Recurse) {
        $fileUri = [System.Uri]$file.FullName
        $relative = [System.Uri]::UnescapeDataString(
            $rootUri.MakeRelativeUri($fileUri).ToString()
        )
        $filesByRelativePath[$relative] = $file.FullName
    }

    [string[]]$relativePaths = @($filesByRelativePath.Keys)
    # Python's WindowsPath ordering is case-insensitive. Match it so catalogs
    # generated on Windows or a case-sensitive build host verify identically.
    [array]::Sort($relativePaths, [System.StringComparer]::OrdinalIgnoreCase)
    $stream = New-Object System.IO.MemoryStream
    try {
        foreach ($relative in $relativePaths) {
            $nameBytes = [System.Text.Encoding]::UTF8.GetBytes($relative)
            $lengthBytes = [BitConverter]::GetBytes([uint32]$nameBytes.Length)
            if ([BitConverter]::IsLittleEndian) {
                [array]::Reverse($lengthBytes)
            }
            $stream.Write($lengthBytes, 0, $lengthBytes.Length)
            $stream.Write($nameBytes, 0, $nameBytes.Length)
            $fileHash = (
                Get-FileHash -LiteralPath $filesByRelativePath[$relative] -Algorithm SHA256
            ).Hash
            $hashBytes = Convert-HexToBytes -Hex $fileHash
            $stream.Write($hashBytes, 0, $hashBytes.Length)
        }
        $sha256 = [System.Security.Cryptography.SHA256]::Create()
        try {
            $digest = $sha256.ComputeHash($stream.ToArray())
        } finally {
            $sha256.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
    return ([BitConverter]::ToString($digest) -replace '-', '').ToLowerInvariant()
}

function Get-RequiredPropertyValue {
    param(
        [object]$Value,
        [string]$Name,
        [string]$Message
    )

    if ($null -eq $Value) {
        throw $Message
    }
    $property = $Value.PSObject.Properties[$Name]
    if ($null -eq $property) {
        throw $Message
    }
    return $property.Value
}

function Test-SafeCatalogIdentifier {
    param([object]$Value)

    return (
        $Value -is [string] -and
        $Value -cmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'
    )
}

function Test-LowercaseSha256 {
    param([object]$Value)

    return $Value -is [string] -and $Value -cmatch '^[0-9a-f]{64}$'
}

function Test-PositiveFiniteNumber {
    param([object]$Value)

    if ($null -eq $Value -or $Value -is [bool]) {
        return $false
    }
    $numericTypes = @(
        [System.TypeCode]::SByte,
        [System.TypeCode]::Byte,
        [System.TypeCode]::Int16,
        [System.TypeCode]::UInt16,
        [System.TypeCode]::Int32,
        [System.TypeCode]::UInt32,
        [System.TypeCode]::Int64,
        [System.TypeCode]::UInt64,
        [System.TypeCode]::Single,
        [System.TypeCode]::Double,
        [System.TypeCode]::Decimal
    )
    if ($numericTypes -notcontains [System.Type]::GetTypeCode($Value.GetType())) {
        return $false
    }
    try {
        $number = [Convert]::ToDouble(
            $Value,
            [System.Globalization.CultureInfo]::InvariantCulture
        )
    } catch {
        return $false
    }
    return (
        -not [double]::IsNaN($number) -and
        -not [double]::IsInfinity($number) -and
        $number -gt 0.0
    )
}

function Test-NonNegativeInt32 {
    param([object]$Value)

    if ($null -eq $Value -or $Value -is [bool]) {
        return $false
    }
    $integerTypes = @(
        [System.TypeCode]::SByte,
        [System.TypeCode]::Byte,
        [System.TypeCode]::Int16,
        [System.TypeCode]::UInt16,
        [System.TypeCode]::Int32,
        [System.TypeCode]::UInt32,
        [System.TypeCode]::Int64,
        [System.TypeCode]::UInt64
    )
    if ($integerTypes -notcontains [System.Type]::GetTypeCode($Value.GetType())) {
        return $false
    }
    try {
        $number = [decimal]$Value
    } catch {
        return $false
    }
    return $number -ge 0 -and $number -le [int]::MaxValue
}

function Get-EntryTargetEnvironments {
    param([object]$Entry)

    $property = if ($null -eq $Entry) {
        $null
    } else {
        $Entry.PSObject.Properties['target_environments']
    }
    if ($null -eq $property) {
        throw 'Catalog entry target_environments must be explicit.'
    }
    $rawAllowlist = $property.Value
    if (
        $rawAllowlist -is [string] -or
        $rawAllowlist -isnot [System.Collections.IList] -or
        $rawAllowlist.Count -eq 0
    ) {
        throw 'Catalog entry target_environments must be a nonempty array.'
    }

    $allowlist = New-Object System.Collections.ArrayList
    foreach ($environment in $rawAllowlist) {
        if (-not (Test-SafeCatalogIdentifier -Value $environment)) {
            throw 'Catalog entry target_environments contains an unsafe identifier.'
        }
        if ($allowlist.Contains([string]$environment)) {
            throw 'Catalog entry target_environments contains a duplicate.'
        }
        [void]$allowlist.Add([string]$environment)
    }
    return $allowlist.ToArray()
}

function Get-ManifestTargetEnvironments {
    param([object]$Manifest)

    $property = if ($null -eq $Manifest) {
        $null
    } else {
        $Manifest.PSObject.Properties['target_environments']
    }
    if ($null -eq $property) {
        throw 'Catalog target_environments must be explicit.'
    }
    $rawAllowlist = $property.Value
    if (
        $rawAllowlist -is [string] -or
        $rawAllowlist -isnot [System.Collections.IList] -or
        $rawAllowlist.Count -eq 0
    ) {
        throw 'Catalog target_environments must be a nonempty array.'
    }

    $allowlist = New-Object System.Collections.ArrayList
    foreach ($environment in $rawAllowlist) {
        if (-not (Test-SafeCatalogIdentifier -Value $environment)) {
            throw 'Catalog target_environments contains an unsafe identifier.'
        }
        if ($allowlist.Contains([string]$environment)) {
            throw 'Catalog target_environments contains a duplicate.'
        }
        [void]$allowlist.Add([string]$environment)
    }
    return $allowlist.ToArray()
}

function Test-ExactTargetEnvironments {
    param(
        [string[]]$Actual,
        [string[]]$Expected
    )

    if ($Actual.Count -ne $Expected.Count) {
        return $false
    }
    for ($index = 0; $index -lt $Expected.Count; $index += 1) {
        if (-not $Actual[$index].Equals(
            $Expected[$index],
            [System.StringComparison]::Ordinal
        )) {
            return $false
        }
    }
    return $true
}

function Test-TargetEnvironmentAllowed {
    param(
        [string[]]$TargetEnvironments,
        [string]$TargetEnvironment
    )

    foreach ($environment in $TargetEnvironments) {
        if ($environment.Equals(
            $TargetEnvironment,
            [System.StringComparison]::Ordinal
        )) {
            return $true
        }
    }
    return $false
}

function Get-Utf8Sha256 {
    param([string]$Text)

    $utf8 = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $digest = $sha256.ComputeHash($utf8.GetBytes($Text))
    } finally {
        $sha256.Dispose()
    }
    return ([BitConverter]::ToString($digest) -replace '-', '').ToLowerInvariant()
}

function Get-CatalogIdentitySha256 {
    param([object]$Manifest)

    $algorithmVersion = Get-RequiredPropertyValue `
        -Value $Manifest `
        -Name 'algorithm_version' `
        -Message 'Catalog algorithm_version is missing.'
    if (
        $algorithmVersion -isnot [string] -or
        -not $algorithmVersion.Equals('3', [System.StringComparison]::Ordinal)
    ) {
        throw 'Only catalog algorithm version 3 is supported by this script artifact.'
    }
    $materializedApps = Get-RequiredPropertyValue `
        -Value $Manifest `
        -Name 'materialized_apps' `
        -Message 'Catalog materialized_apps is missing.'
    if ($materializedApps -isnot [bool] -or -not $materializedApps) {
        throw 'Catalog algorithm version 3 requires materialized_apps=true.'
    }
    $manifestTargetEnvironments = @(
        Get-ManifestTargetEnvironments -Manifest $Manifest
    )
    $entriesProperty = if ($null -eq $Manifest) {
        $null
    } else {
        $Manifest.PSObject.Properties['entries']
    }
    if ($null -eq $entriesProperty) {
        throw 'Catalog entries are missing.'
    }
    $rawEntries = $entriesProperty.Value
    if ($rawEntries -isnot [System.Collections.IList] -or $rawEntries.Count -eq 0) {
        throw 'Catalog entries must be a nonempty array.'
    }

    $identityEntries = New-Object System.Collections.ArrayList
    foreach ($entry in $rawEntries) {
        $scenarioId = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'id' `
            -Message 'Catalog entry id is missing.'
        if (-not (Test-SafeCatalogIdentifier -Value $scenarioId)) {
            throw 'Catalog entry id is invalid.'
        }
        $appSha256 = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'app_sha256' `
            -Message "Catalog entry $scenarioId app_sha256 is missing."
        if (-not (Test-LowercaseSha256 -Value $appSha256)) {
            throw "Catalog entry $scenarioId app_sha256 is invalid."
        }
        $workflowSha256 = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'workflow_sha256' `
            -Message "Catalog entry $scenarioId workflow_sha256 is missing."
        if (-not (Test-LowercaseSha256 -Value $workflowSha256)) {
            throw "Catalog entry $scenarioId workflow_sha256 is invalid."
        }
        $expectedDuration = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'expected_duration_seconds' `
            -Message "Catalog entry $scenarioId expected_duration_seconds is missing."
        if (-not (Test-PositiveFiniteNumber -Value $expectedDuration)) {
            throw "Catalog entry $scenarioId expected_duration_seconds is invalid."
        }
        $weight = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'weight' `
            -Message "Catalog entry $scenarioId weight is missing."
        if (-not (Test-PositiveFiniteNumber -Value $weight)) {
            throw "Catalog entry $scenarioId weight is invalid."
        }
        $targetEnvironments = @(Get-EntryTargetEnvironments -Entry $entry)
        if (-not (
            Test-ExactTargetEnvironments `
                -Actual $targetEnvironments `
                -Expected $manifestTargetEnvironments
        )) {
            throw (
                "Catalog entry $scenarioId target_environments must exactly " +
                'match the catalog target_environments.'
            )
        }

        # Key order exactly matches Python json.dumps(sort_keys=True). Identity
        # strings are restricted to safe ASCII identifiers and lowercase hashes.
        [void]$identityEntries.Add([ordered]@{
            app_sha256 = [string]$appSha256
            expected_duration_seconds = $expectedDuration
            id = [string]$scenarioId
            target_environments = @($targetEnvironments)
            weight = $weight
            workflow_sha256 = [string]$workflowSha256
        })
    }
    $identity = [ordered]@{
        algorithm_version = [string]$algorithmVersion
        entries = @($identityEntries)
        materialized_apps = $true
        target_environments = @($manifestTargetEnvironments)
    }
    $canonicalJson = $identity | ConvertTo-Json -Compress -Depth 8
    # Json.NET emits an uppercase exponent while Python's JSON encoder emits
    # lowercase. Restrict replacement to unquoted numeric tokens.
    $canonicalJson = $canonicalJson -creplace '(?<=[0-9])E(?=[+-]?[0-9]+[,}])', 'e'
    return Get-Utf8Sha256 -Text $canonicalJson
}

function Get-DeterministicUnitInterval {
    param(
        [int]$Seed,
        [long]$RotationCounter,
        [string]$Purpose = 'selection'
    )

    $digest = Get-Utf8Sha256 -Text (
        '{0}:{1}:{2}' -f $Purpose, $Seed, $RotationCounter
    )
    # The first 48 bits fit exactly in a double, making this stable across
    # Windows PowerShell and PowerShell 7 Random implementations.
    $numerator = [Convert]::ToInt64($digest.Substring(0, 12), 16)
    return [double]$numerator / 281474976710656.0
}

function Select-WeightedEntryAtUnitInterval {
    param(
        [object[]]$Entries,
        [double]$UnitInterval
    )

    if (
        $Entries.Count -eq 0 -or
        [double]::IsNaN($UnitInterval) -or
        [double]::IsInfinity($UnitInterval) -or
        $UnitInterval -lt 0.0 -or
        $UnitInterval -ge 1.0
    ) {
        throw 'Weighted catalog selection inputs are invalid.'
    }

    $totalWeight = 0.0
    foreach ($entry in $Entries) {
        if (-not (Test-PositiveFiniteNumber -Value $entry.weight)) {
            throw 'Catalog entry weight is invalid during selection.'
        }
        $totalWeight += [double]$entry.weight
        if ([double]::IsInfinity($totalWeight)) {
            throw 'Catalog entry weight total is not finite.'
        }
    }
    if ($totalWeight -le 0.0 -or [double]::IsNaN($totalWeight)) {
        throw 'Catalog entry weight total is invalid.'
    }

    $target = $UnitInterval * $totalWeight
    $cumulativeWeight = 0.0
    foreach ($entry in $Entries) {
        $cumulativeWeight += [double]$entry.weight
        if ($target -lt $cumulativeWeight) {
            return $entry
        }
    }
    return $Entries[$Entries.Count - 1]
}

function Select-DeterministicWeightedEntry {
    param(
        [object[]]$Entries,
        [object[]]$RecentIds = @(),
        [int]$Seed,
        [long]$RotationCounter,
        [int]$RecentHistoryCount
    )

    if ($Entries.Count -eq 0 -or $RecentHistoryCount -lt 0) {
        throw 'Catalog selection requires entries and nonnegative history.'
    }
    $exclusionCount = [math]::Min(
        $RecentHistoryCount,
        [math]::Min($RecentIds.Count, [math]::Max(0, $Entries.Count - 1))
    )
    $excludedIds = New-Object System.Collections.ArrayList
    for (
        $index = $RecentIds.Count - $exclusionCount;
        $index -lt $RecentIds.Count;
        $index += 1
    ) {
        if ($index -ge 0) {
            [void]$excludedIds.Add([string]$RecentIds[$index])
        }
    }
    $candidates = @(
        $Entries |
            Where-Object { -not $excludedIds.Contains([string]$_.id) }
    )
    if ($candidates.Count -eq 0) {
        $candidates = @($Entries)
    }
    $unitInterval = Get-DeterministicUnitInterval `
        -Seed $Seed `
        -RotationCounter $RotationCounter `
        -Purpose 'selection'
    return Select-WeightedEntryAtUnitInterval `
        -Entries $candidates `
        -UnitInterval $unitInterval
}

function Resolve-CatalogEntries {
    param(
        [object]$Manifest,
        [string]$ResolvedCatalogRoot,
        [bool]$ValidateHashes,
        [string]$TargetEnvironment
    )

    if (
        $Manifest.catalog_format -isnot [string] -or
        -not $Manifest.catalog_format.Equals(
            'innervision-static-variation-catalog/v1',
            [System.StringComparison]::Ordinal
        )
    ) {
        throw 'Unsupported catalog format.'
    }
    if (
        $Manifest.algorithm_version -isnot [string] -or
        -not $Manifest.algorithm_version.Equals(
            '3',
            [System.StringComparison]::Ordinal
        )
    ) {
        throw 'Only catalog algorithm version 3 is supported by this script artifact.'
    }
    if ($Manifest.materialized_apps -isnot [bool] -or -not $Manifest.materialized_apps) {
        throw 'Catalog algorithm version 3 requires materialized app sources.'
    }
    if (-not (Test-NonNegativeInt32 -Value $Manifest.count)) {
        throw 'Catalog count is invalid.'
    }
    if (
        $Manifest.entries -isnot [System.Collections.IList] -or
        [int]$Manifest.count -lt 1 -or
        [int]$Manifest.count -ne $Manifest.entries.Count
    ) {
        throw 'Catalog count does not match its nonempty entries array.'
    }
    $manifestTargetEnvironments = @(
        Get-ManifestTargetEnvironments -Manifest $Manifest
    )
    if (-not (
        Test-TargetEnvironmentAllowed `
            -TargetEnvironments $manifestTargetEnvironments `
            -TargetEnvironment $TargetEnvironment
    )) {
        throw 'Catalog does not allow the active target environment.'
    }
    $declaredCatalogSha256 = Get-RequiredPropertyValue `
        -Value $Manifest `
        -Name 'catalog_sha256' `
        -Message 'Catalog catalog_sha256 is missing.'
    if (-not (Test-LowercaseSha256 -Value $declaredCatalogSha256)) {
        throw 'Catalog catalog_sha256 is invalid.'
    }
    $computedCatalogSha256 = Get-CatalogIdentitySha256 -Manifest $Manifest
    if (-not ([string]$declaredCatalogSha256).Equals(
        $computedCatalogSha256,
        [System.StringComparison]::Ordinal
    )) {
        throw 'Catalog identity hash mismatch.'
    }

    $resolvedEntries = New-Object System.Collections.ArrayList
    $seenIds = New-Object System.Collections.ArrayList
    $seenIndexes = New-Object System.Collections.ArrayList
    $seenAppPaths = @{}
    $seenWorkflowPaths = @{}
    foreach ($entry in @($Manifest.entries)) {
        $scenarioId = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'id' `
            -Message 'Catalog entry id is missing.'
        if (-not (Test-SafeCatalogIdentifier -Value $scenarioId)) {
            throw 'Catalog entry id is invalid.'
        }
        if ($seenIds.Contains([string]$scenarioId)) {
            throw "Catalog contains duplicate entry ID $scenarioId."
        }
        [void]$seenIds.Add([string]$scenarioId)

        $index = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'index' `
            -Message "Catalog entry $scenarioId index is missing."
        if (
            -not (Test-NonNegativeInt32 -Value $index) -or
            $seenIndexes.Contains([int]$index)
        ) {
            throw "Catalog entry $scenarioId index is invalid or duplicate."
        }
        [void]$seenIndexes.Add([int]$index)

        $name = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'name' `
            -Message "Catalog entry $scenarioId name is missing."
        if (
            $name -isnot [string] -or
            [string]::IsNullOrWhiteSpace($name) -or
            $name.Length -gt 512
        ) {
            throw "Catalog entry $scenarioId name is invalid."
        }
        $appPathValue = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'app_path' `
            -Message "Catalog entry $scenarioId app_path is missing."
        $workflowPathValue = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'workflow_path' `
            -Message "Catalog entry $scenarioId workflow_path is missing."
        if (
            $appPathValue -isnot [string] -or
            [string]::IsNullOrWhiteSpace($appPathValue) -or
            $workflowPathValue -isnot [string] -or
            [string]::IsNullOrWhiteSpace($workflowPathValue)
        ) {
            throw "Catalog entry $scenarioId paths are invalid."
        }
        $expectedDuration = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'expected_duration_seconds' `
            -Message "Catalog entry $scenarioId expected_duration_seconds is missing."
        if (-not (Test-PositiveFiniteNumber -Value $expectedDuration)) {
            throw "Catalog entry $scenarioId expected_duration_seconds is invalid."
        }
        $weight = Get-RequiredPropertyValue `
            -Value $entry `
            -Name 'weight' `
            -Message "Catalog entry $scenarioId weight is missing."
        if (-not (Test-PositiveFiniteNumber -Value $weight)) {
            throw "Catalog entry $scenarioId weight is invalid."
        }
        $targetEnvironments = @(Get-EntryTargetEnvironments -Entry $entry)
        if (-not (
            Test-TargetEnvironmentAllowed `
                -TargetEnvironments $targetEnvironments `
                -TargetEnvironment $TargetEnvironment
        )) {
            throw "Catalog entry $scenarioId does not allow target environment."
        }

        $appPath = [System.IO.Path]::GetFullPath(
            (Join-Path $ResolvedCatalogRoot $appPathValue)
        )
        $workflowPath = [System.IO.Path]::GetFullPath(
            (Join-Path $ResolvedCatalogRoot $workflowPathValue)
        )
        if (-not $appPath.StartsWith(
            $ResolvedCatalogRoot + '\',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Catalog app path escapes the catalog root for entry $scenarioId."
        }
        if (-not $workflowPath.StartsWith(
            $ResolvedCatalogRoot + '\',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Catalog workflow path escapes the catalog root for entry $scenarioId."
        }
        if ($seenAppPaths.ContainsKey($appPath)) {
            throw "Catalog contains duplicate app path for entry $scenarioId."
        }
        if ($seenWorkflowPaths.ContainsKey($workflowPath)) {
            throw "Catalog contains duplicate workflow path for entry $scenarioId."
        }
        $seenAppPaths[$appPath] = $true
        $seenWorkflowPaths[$workflowPath] = $true
        if (-not (Test-Path -LiteralPath (Join-Path $appPath 'package.json') -PathType Leaf)) {
            throw "Generated app source is missing for entry $scenarioId."
        }
        if (-not (Test-Path -LiteralPath $workflowPath -PathType Leaf)) {
            throw "Workflow is missing for entry $scenarioId."
        }

        $workflowSha256 = [string]$entry.workflow_sha256
        $appSha256 = [string]$entry.app_sha256
        if ($ValidateHashes) {
            $workflowHash = (
                Get-FileHash -LiteralPath $workflowPath -Algorithm SHA256
            ).Hash.ToLowerInvariant()
            if (-not $workflowHash.Equals(
                $workflowSha256,
                [System.StringComparison]::Ordinal
            )) {
                throw "Workflow hash mismatch for entry $scenarioId."
            }
            $appHash = Get-TreeSha256 -Path $appPath
            if (-not $appHash.Equals(
                $appSha256,
                [System.StringComparison]::Ordinal
            )) {
                throw "App source hash mismatch for entry $scenarioId."
            }
        }

        [void]$resolvedEntries.Add([pscustomobject]@{
            id = [string]$scenarioId
            index = [int]$index
            name = [string]$name
            appPath = $appPath
            workflowPath = $workflowPath
            workflowSha256 = $workflowSha256
            appSha256 = $appSha256
            expectedDurationSeconds = [double]$expectedDuration
            weight = [double]$weight
            targetEnvironments = @($targetEnvironments)
        })
    }
    if ([int]$Manifest.count -ne $resolvedEntries.Count) {
        throw (
            "Catalog declares $($Manifest.count) entries but " +
            "$($resolvedEntries.Count) runnable apps were found."
        )
    }
    return @($resolvedEntries)
}

function Stop-StaleCatalogProcesses {
    param(
        [string]$ResolvedElectronExe,
        [string]$ResolvedCatalogRoot
    )

    $stale = @(
        Get-CimInstance Win32_Process -Filter "Name = 'electron.exe'" `
            -ErrorAction SilentlyContinue |
            Where-Object {
                $_.ExecutablePath -and
                $_.ExecutablePath.Equals(
                    $ResolvedElectronExe,
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -and
                $_.CommandLine -and
                $_.CommandLine.IndexOf(
                    $ResolvedCatalogRoot,
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0 -and
                $_.CommandLine -match '(?i)--synth-rotator'
            }
    )
    foreach ($processInfo in $stale) {
        $process = Get-Process -Id $processInfo.ProcessId -ErrorAction SilentlyContinue
        if ($null -ne $process) {
            Stop-ProcessTree -Process $process
        }
    }
    return $stale.Count
}

function Get-TreeBytes {
    param([string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        return 0L
    }
    $measurement = (
        Get-ChildItem -LiteralPath $Path -File -Recurse -ErrorAction SilentlyContinue |
            Measure-Object -Property Length -Sum
    )
    if ($null -eq $measurement.Sum) {
        return 0L
    }
    return [long]$measurement.Sum
}

function Rotate-MetadataLog {
    param(
        [string]$Path,
        [int]$MaximumMegabytes
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return
    }
    $file = Get-Item -LiteralPath $Path
    if ($file.Length -lt ([long]$MaximumMegabytes * 1MB)) {
        return
    }
    $archiveName = '{0}-{1}.jsonl' -f (
        [System.IO.Path]::GetFileNameWithoutExtension($file.Name),
        [datetime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
    )
    Move-Item -LiteralPath $Path -Destination (Join-Path $script:MetadataArchiveRoot $archiveName)
}

function Invoke-OutputPrune {
    param([string]$ActiveRunDirectory)

    Rotate-MetadataLog -Path $script:StatePath -MaximumMegabytes $MetadataLogMaxMB
    Rotate-MetadataLog -Path $script:HeartbeatPath -MaximumMegabytes $MetadataLogMaxMB

    $cutoff = [datetime]::UtcNow.AddDays(-$RetentionDays)
    foreach ($directory in @(
        Get-ChildItem -LiteralPath $script:RunsRoot -Directory -ErrorAction SilentlyContinue
    )) {
        if (
            $directory.LastWriteTimeUtc -lt $cutoff -and
            $directory.FullName -ne $ActiveRunDirectory
        ) {
            Remove-Item -LiteralPath $directory.FullName -Recurse -Force `
                -ErrorAction SilentlyContinue
        }
    }
    foreach ($archive in @(
        Get-ChildItem -LiteralPath $script:MetadataArchiveRoot -File `
            -ErrorAction SilentlyContinue
    )) {
        if ($archive.LastWriteTimeUtc -lt $cutoff) {
            Remove-Item -LiteralPath $archive.FullName -Force -ErrorAction SilentlyContinue
        }
    }

    $maximumBytes = [long]($MaxOutputGB * 1GB)
    $totalBytes = Get-TreeBytes -Path $script:ResolvedOutputRoot
    if ($totalBytes -le $maximumBytes) {
        return
    }

    $candidates = New-Object System.Collections.ArrayList
    foreach ($directory in @(
        Get-ChildItem -LiteralPath $script:RunsRoot -Directory -ErrorAction SilentlyContinue
    )) {
        if ($directory.FullName -ne $ActiveRunDirectory) {
            [void]$candidates.Add($directory)
        }
    }
    foreach ($archive in @(
        Get-ChildItem -LiteralPath $script:MetadataArchiveRoot -File `
            -ErrorAction SilentlyContinue
    )) {
        [void]$candidates.Add($archive)
    }

    foreach ($candidate in @($candidates | Sort-Object LastWriteTimeUtc)) {
        if ($totalBytes -le $maximumBytes) {
            break
        }
        $candidateBytes = if ($candidate.PSIsContainer) {
            Get-TreeBytes -Path $candidate.FullName
        } else {
            [long]$candidate.Length
        }
        Remove-Item -LiteralPath $candidate.FullName -Recurse -Force `
            -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $candidate.FullName)) {
            $totalBytes = [math]::Max(0L, $totalBytes - $candidateBytes)
        }
    }
}

function Get-SafeName {
    param([string]$Value)

    $safe = $Value -replace '[^A-Za-z0-9._-]', '-'
    $safe = $safe.Trim('-')
    if ($safe.Length -gt 60) {
        $safe = $safe.Substring(0, 60)
    }
    if ([string]::IsNullOrWhiteSpace($safe)) {
        return 'workflow'
    }
    return $safe
}

function Test-StopRequested {
    return Test-Path -LiteralPath $script:ResolvedStopMarker
}

function Wait-WithStopCheck {
    param([int]$Seconds)

    for ($second = 0; $second -lt $Seconds; $second += 1) {
        if (Test-StopRequested) {
            return $true
        }
        Start-Sleep -Seconds 1
    }
    return $false
}

if ($MinRotationMinutes -gt $MaxRotationMinutes) {
    throw '-MinRotationMinutes cannot exceed -MaxRotationMinutes.'
}
if ($MinimumDisplayDpi -gt $MaximumDisplayDpi) {
    throw '-MinimumDisplayDpi cannot exceed -MaximumDisplayDpi.'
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
}
if ($PlaybackMode -eq 'verified') {
    if ([string]::IsNullOrWhiteSpace($GeminiModel)) {
        throw '-PlaybackMode verified requires an explicit -GeminiModel.'
    }
    if ($GeminiModel -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
        throw '-GeminiModel contains unsupported characters.'
    }
}
if (
    -not [string]::IsNullOrWhiteSpace($TargetAuthProbeUrl) -and
    (
        Test-ReservedTargetAuthEnvironmentVariable `
            -Name $TargetAuthTokenEnvironmentVariable
    )
) {
    throw (
        'Target authentication environment variable must not reuse a ' +
        'child-runtime or provider credential name.'
    )
}
if (-not (Test-Path -LiteralPath $CatalogRoot -PathType Container)) {
    throw "Catalog root does not exist: $CatalogRoot"
}

$playbackProvider = if ($PlaybackMode -eq 'verified') {
    'gemini'
} else {
    'local'
}
$runtimeSecretAllowlist = if ($PlaybackMode -eq 'verified') {
    @('GEMINI_API_KEY')
} else {
    @()
}
$script:DiagnosticSecretEnvironmentVariables = @(
    $TargetAuthTokenEnvironmentVariable
)
if ($PlaybackMode -eq 'verified') {
    $script:DiagnosticSecretEnvironmentVariables += 'GEMINI_API_KEY'
}

$script:ResolvedCatalogRoot = (Resolve-Path -LiteralPath $CatalogRoot).Path.TrimEnd('\')
if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $script:ResolvedCatalogRoot 'manifest.json'
}
if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    throw "Catalog manifest does not exist: $ManifestPath"
}
$manifestItem = Get-Item -LiteralPath $ManifestPath
if (($manifestItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
    throw 'Catalog manifest cannot be a symbolic link or reparse point.'
}
$resolvedManifestPath = (Resolve-Path -LiteralPath $ManifestPath).Path
if (-not $resolvedManifestPath.StartsWith(
    $script:ResolvedCatalogRoot + '\',
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Catalog manifest must remain under the catalog root.'
}

if ([string]::IsNullOrWhiteSpace($OutputRoot)) {
    $OutputRoot = Join-Path $script:ResolvedCatalogRoot 'rotator-output'
}
New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
$script:ResolvedOutputRoot = (Resolve-Path -LiteralPath $OutputRoot).Path.TrimEnd('\')
$script:RunsRoot = Join-Path $script:ResolvedOutputRoot 'runs'
$script:MetadataArchiveRoot = Join-Path $script:ResolvedOutputRoot 'metadata-archive'
New-Item -ItemType Directory -Force -Path $script:RunsRoot | Out-Null
New-Item -ItemType Directory -Force -Path $script:MetadataArchiveRoot | Out-Null
$script:StatePath = Join-Path $script:ResolvedOutputRoot 'state.jsonl'
$script:HeartbeatPath = Join-Path $script:ResolvedOutputRoot 'heartbeat.jsonl'
if ([string]::IsNullOrWhiteSpace($StopMarker)) {
    $StopMarker = Join-Path $script:ResolvedOutputRoot 'STOP'
}
$script:ResolvedStopMarker = [System.IO.Path]::GetFullPath($StopMarker)
$desktopProcess = $null

$mutex = New-Object System.Threading.Mutex -ArgumentList @(
    $false,
    'Global\InnervisionSynth24x7Rotator'
)
$ownsMutex = $false
try {
    try {
        $ownsMutex = $mutex.WaitOne(0, $false)
    } catch [System.Threading.AbandonedMutexException] {
        $ownsMutex = $true
    }
    if (-not $ownsMutex) {
        throw 'Another Windows synth rotator instance is already running.'
    }

    $diskMeasurement = Get-FreeDiskMeasurement `
        -Path $script:ResolvedOutputRoot `
        -RequiredGigabytes $MinimumFreeDiskGB
    $interactiveMeasurement = Get-InteractiveExplorerMeasurement
    $displayMeasurement = Get-PrimaryDisplayMeasurement
    $script:ResolvedElectronExe = Resolve-ElectronExecutable `
        -RequestedPath $ElectronExe `
        -ResolvedCatalogRoot $script:ResolvedCatalogRoot
    $resolvedPythonExecutable = ''
    if (-not [string]::IsNullOrWhiteSpace($PythonExecutable)) {
        $pythonItem = Get-Item -LiteralPath $PythonExecutable -Force -ErrorAction SilentlyContinue
        if ($null -eq $pythonItem -or $pythonItem.PSIsContainer) {
            throw 'Configured Synth Python executable does not exist.'
        }
        if (($pythonItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw 'Configured Synth Python executable cannot be a reparse point.'
        }
        $resolvedPythonExecutable = $pythonItem.FullName
    }
    $resolvedDesktopExe = [System.IO.Path]::GetFullPath($DesktopExe)
    $desktopVersionMeasurement = Assert-DesktopExecutable `
        -Path $resolvedDesktopExe `
        -RequiredVersion $RequiredDesktopVersion
    $targetAuthMeasurement = Invoke-TargetAuthPreflight `
        -ProbeUrl $TargetAuthProbeUrl `
        -CredentialEnvironmentVariable $TargetAuthTokenEnvironmentVariable `
        -TimeoutSeconds $PreflightHttpTimeoutSeconds
    $geminiMeasurement = if ($PlaybackMode -eq 'verified') {
        Invoke-GeminiModelPreflight `
            -Model $GeminiModel `
            -TimeoutSeconds $PreflightHttpTimeoutSeconds
    } else {
        [pscustomobject]@{
            enabled = $false
            statusCode = $null
            model = $null
            supportsGenerateContent = $false
        }
    }
    $desktopHealthMeasurement = Invoke-DesktopHealthPreflight `
        -Path $resolvedDesktopExe `
        -SessionId $interactiveMeasurement.sessionId `
        -StabilitySeconds $DesktopStabilitySeconds `
        -AdditionalSensitiveEnvironmentVariables (
            $script:DiagnosticSecretEnvironmentVariables
        )
    $desktopProcess = $desktopHealthMeasurement.process

    Write-State -Event 'preflight_passed' -Data @{
        availableFreeDiskGB = $diskMeasurement.availableGigabytes
        minimumFreeDiskGB = $diskMeasurement.requiredGigabytes
        interactiveSessionId = $interactiveMeasurement.sessionId
        explorerProcessId = $interactiveMeasurement.explorerProcessId
        primaryDisplayWidth = $displayMeasurement.width
        primaryDisplayHeight = $displayMeasurement.height
        primaryDisplayDpiX = $displayMeasurement.dpiX
        primaryDisplayDpiY = $displayMeasurement.dpiY
        minimumDisplayWidth = $MinimumPrimaryDisplayWidth
        minimumDisplayHeight = $MinimumPrimaryDisplayHeight
        minimumDisplayDpi = $MinimumDisplayDpi
        maximumDisplayDpi = $MaximumDisplayDpi
        desktopRequiredVersion = $desktopVersionMeasurement.requiredVersion
        desktopProductVersion = $desktopVersionMeasurement.productVersion
        desktopFileVersion = $desktopVersionMeasurement.fileVersion
        desktopVersionMetadata = $desktopVersionMeasurement.matchingMetadata
        desktopProcessId = $desktopHealthMeasurement.processId
        desktopStartedByPreflight = $desktopHealthMeasurement.startedByPreflight
        desktopStabilitySeconds = $desktopHealthMeasurement.stabilitySeconds
        targetAuthProbeEnabled = $targetAuthMeasurement.enabled
        targetAuthStatusCode = $targetAuthMeasurement.statusCode
        playbackMode = $PlaybackMode
        geminiProbeEnabled = $geminiMeasurement.enabled
        geminiStatusCode = $geminiMeasurement.statusCode
        geminiModel = $geminiMeasurement.model
        geminiSupportsGenerateContent = (
            $geminiMeasurement.supportsGenerateContent
        )
    }
    Write-State -Event 'desktop_started' -Data @{
        processId = $desktopHealthMeasurement.processId
        requiredVersion = $RequiredDesktopVersion
        startedByPreflight = $desktopHealthMeasurement.startedByPreflight
    }

    $manifest = (
        Get-Content -LiteralPath $resolvedManifestPath -Raw -Encoding UTF8 |
            ConvertFrom-Json
    )
    $entries = @(
        Resolve-CatalogEntries `
            -Manifest $manifest `
            -ResolvedCatalogRoot $script:ResolvedCatalogRoot `
            -ValidateHashes:(-not $SkipHashValidation.IsPresent) `
            -TargetEnvironment $TargetEnvironment
    )

    $staleCount = Stop-StaleCatalogProcesses `
        -ResolvedElectronExe $script:ResolvedElectronExe `
        -ResolvedCatalogRoot $script:ResolvedCatalogRoot
    Write-State -Event 'catalog_loaded' -Data @{
        catalogSha256 = [string]$manifest.catalog_sha256
        entryCount = $entries.Count
        staleProcessTreesStopped = $staleCount
        hashValidation = -not $SkipHashValidation.IsPresent
        algorithmVersion = [string]$manifest.algorithm_version
        targetEnvironment = $TargetEnvironment
    }

    $actualRotationSeed = $RotationSeed
    $durationRandom = New-Object System.Random -ArgumentList $actualRotationSeed
    Write-State -Event 'rotator_started' -Data @{
        rotationSeed = $actualRotationSeed
        minimumRotationMinutes = $MinRotationMinutes
        maximumRotationMinutes = $MaxRotationMinutes
        recentHistoryCount = $RecentHistoryCount
        heartbeatSeconds = $HeartbeatSeconds
        retentionDays = $RetentionDays
        maximumOutputGB = $MaxOutputGB
        playbackMode = $PlaybackMode
        playbackProvider = $playbackProvider
        targetEnvironment = $TargetEnvironment
        geminiModel = if ($PlaybackMode -eq 'verified') {
            $GeminiModel
        } else {
            $null
        }
    }
    $effectiveHistoryCount = [math]::Min(
        $RecentHistoryCount,
        [math]::Max(0, $entries.Count - 1)
    )
    $recentIds = New-Object System.Collections.ArrayList
    $currentSynthProcess = $null
    $activeRunDirectory = ''
    $nextPruneAt = [datetime]::UtcNow
    $rotationNumber = 0

    try {
        while (-not (Test-StopRequested)) {
            $entry = Select-DeterministicWeightedEntry `
                -Entries $entries `
                -RecentIds @($recentIds) `
                -Seed $actualRotationSeed `
                -RotationCounter $rotationNumber `
                -RecentHistoryCount $effectiveHistoryCount
            [void]$recentIds.Add($entry.id)
            while ($recentIds.Count -gt $effectiveHistoryCount) {
                $recentIds.RemoveAt(0)
            }

            $rotationNumber += 1
            $rotationMinutes = if ($MinRotationMinutes -eq $MaxRotationMinutes) {
                $MinRotationMinutes
            } else {
                $durationRandom.Next($MinRotationMinutes, $MaxRotationMinutes + 1)
            }
            $rotationStartedAt = [datetime]::UtcNow
            $rotationDeadline = $rotationStartedAt.AddMinutes($rotationMinutes)
            $runName = '{0}-{1:D6}-{2}' -f (
                $rotationStartedAt.ToString('yyyyMMddTHHmmssZ'),
                $rotationNumber,
                (Get-SafeName -Value $entry.id)
            )
            $activeRunDirectory = Join-Path $script:RunsRoot $runName
            New-Item -ItemType Directory -Force -Path $activeRunDirectory | Out-Null
            $synthOutput = Join-Path $activeRunDirectory 'synth-output'
            New-Item -ItemType Directory -Force -Path $synthOutput | Out-Null

            Write-State -Event 'rotation_started' -Data @{
                rotation = $rotationNumber
                workflowId = $entry.id
                workflowSha256 = $entry.workflowSha256
                expectedDurationSeconds = $entry.expectedDurationSeconds
                weight = $entry.weight
                targetEnvironment = $TargetEnvironment
                durationMinutes = $rotationMinutes
                deadline = $rotationDeadline.ToString('o')
            }

            $restartCount = 0
            $currentStdoutPath = ''
            $currentSynthStartedAt = $null
            while (
                [datetime]::UtcNow -lt $rotationDeadline -and
                -not (Test-StopRequested)
            ) {
                try {
                    $previousDesktopId = if (Test-ProcessAlive -Process $desktopProcess) {
                        $desktopProcess.Id
                    } else {
                        0
                    }
                    $desktopProcess = Ensure-DesktopProcess `
                        -TrackedProcess $desktopProcess `
                        -Path $resolvedDesktopExe `
                        -SessionId $interactiveMeasurement.sessionId `
                        -AdditionalSensitiveEnvironmentVariables (
                            $script:DiagnosticSecretEnvironmentVariables
                        )
                    if ($previousDesktopId -ne $desktopProcess.Id) {
                        Write-State -Event 'desktop_started' -Data @{
                            processId = $desktopProcess.Id
                            requiredVersion = $RequiredDesktopVersion
                        }
                    }
                } catch {
                    Write-State -Event 'desktop_restart_failed' -Data @{
                        message = ConvertTo-SanitizedMessage `
                            -Message $_.Exception.Message `
                            -SecretEnvironmentVariables (
                                $script:DiagnosticSecretEnvironmentVariables
                            )
                    }
                }

                if (Test-ProcessAlive -Process $currentSynthProcess) {
                    $unhealthyReason = ''
                    if (Test-OrchestratorExitLogged -StandardOutputPath $currentStdoutPath) {
                        $unhealthyReason = 'orchestrator_exit_logged'
                    } elseif (
                        $null -ne $currentSynthStartedAt -and
                        ([datetime]::UtcNow - $currentSynthStartedAt).TotalSeconds -ge 30 -and
                        -not (
                            Test-OrchestratorProcessPresent `
                                -SynthProcess $currentSynthProcess
                        )
                    ) {
                        $unhealthyReason = 'orchestrator_process_missing'
                    }
                    if (-not [string]::IsNullOrWhiteSpace($unhealthyReason)) {
                        Write-State -Event 'synth_unhealthy' -Data @{
                            workflowId = $entry.id
                            processId = $currentSynthProcess.Id
                            reason = $unhealthyReason
                        }
                        Stop-ProcessTree -Process $currentSynthProcess
                        try {
                            [void]$currentSynthProcess.WaitForExit(5000)
                        } catch {
                            # The next supervision pass will retry cleanup.
                        }
                    }
                }

                if (-not (Test-ProcessAlive -Process $currentSynthProcess)) {
                    if ($null -ne $currentSynthProcess) {
                        $exitCode = Get-ProcessExitCode -Process $currentSynthProcess
                        Write-State -Event 'synth_exited' -Data @{
                            workflowId = $entry.id
                            processId = $currentSynthProcess.Id
                            exitCode = $exitCode
                            restart = $restartCount + 1
                        }
                        Stop-ProcessTree -Process $currentSynthProcess
                    }
                    $currentSynthProcess = $null
                    $restartCount += 1
                    $stdout = Join-Path $activeRunDirectory (
                        'electron-{0:D3}.stdout.log' -f $restartCount
                    )
                    $stderr = Join-Path $activeRunDirectory (
                        'electron-{0:D3}.stderr.log' -f $restartCount
                    )
                    $arguments = @(
                        $entry.appPath,
                        '--synth-rotator',
                        '--auto-run',
                        '--playback-mode', $PlaybackMode,
                        '--provider', $playbackProvider,
                        '--behavior-profile', 'normal',
                        '--loop',
                        '--speed', $PlaybackSpeed.ToString(
                            [System.Globalization.CultureInfo]::InvariantCulture
                        ),
                        '--distractions',
                        '--distraction-freq', $DistractionFrequency.ToString(
                            [System.Globalization.CultureInfo]::InvariantCulture
                        ),
                        '--output', $synthOutput
                    )
                    if ($PlaybackMode -eq 'verified') {
                        $arguments += @(
                            '--gemini-model', $GeminiModel,
                            '--verify-sample-rate', $VerifySampleRate.ToString(
                                'R',
                                [System.Globalization.CultureInfo]::InvariantCulture
                            )
                        )
                    }
                    try {
                        $currentSynthProcess = Start-SynthProcess `
                            -FilePath $script:ResolvedElectronExe `
                            -WorkingDirectory $entry.appPath `
                            -Arguments $arguments `
                            -StandardOutputPath $stdout `
                            -StandardErrorPath $stderr `
                            -PythonExecutable $resolvedPythonExecutable `
                            -AllowedSensitiveEnvironmentVariables (
                                $runtimeSecretAllowlist
                            ) `
                            -AdditionalSensitiveEnvironmentVariables (
                                $script:DiagnosticSecretEnvironmentVariables
                            )
                        $currentStdoutPath = $stdout
                        $currentSynthStartedAt = [datetime]::UtcNow
                        Write-State -Event 'synth_started' -Data @{
                            workflowId = $entry.id
                            processId = $currentSynthProcess.Id
                            restart = $restartCount
                            playbackMode = $PlaybackMode
                            playbackProvider = $playbackProvider
                            geminiModel = if ($PlaybackMode -eq 'verified') {
                                $GeminiModel
                            } else {
                                $null
                            }
                            behaviorProfile = 'normal'
                            distractionFrequency = $DistractionFrequency
                        }
                    } catch {
                        Write-State -Event 'synth_start_failed' -Data @{
                            workflowId = $entry.id
                            restart = $restartCount
                            message = ConvertTo-SanitizedMessage `
                                -Message $_.Exception.Message `
                                -SecretEnvironmentVariables (
                                    $script:DiagnosticSecretEnvironmentVariables
                                )
                        }
                        $currentStdoutPath = ''
                        $currentSynthStartedAt = $null
                    }
                }

                Write-JsonLine -Path $script:HeartbeatPath -Value ([ordered]@{
                    timestamp = (Get-UtcTimestamp)
                    rotation = $rotationNumber
                    workflowId = $entry.id
                    deadline = $rotationDeadline.ToString('o')
                    synthProcessId = if (Test-ProcessAlive -Process $currentSynthProcess) {
                        $currentSynthProcess.Id
                    } else {
                        $null
                    }
                    synthAlive = (Test-ProcessAlive -Process $currentSynthProcess)
                    desktopProcessId = if (Test-ProcessAlive -Process $desktopProcess) {
                        $desktopProcess.Id
                    } else {
                        $null
                    }
                    desktopAlive = (Test-ProcessAlive -Process $desktopProcess)
                    stopRequested = (Test-StopRequested)
                })

                if ([datetime]::UtcNow -ge $nextPruneAt) {
                    Invoke-OutputPrune -ActiveRunDirectory $activeRunDirectory
                    $nextPruneAt = [datetime]::UtcNow.AddMinutes($PruneIntervalMinutes)
                }

                $waitSeconds = $HeartbeatSeconds
                $remainingSeconds = [math]::Ceiling(
                    ($rotationDeadline - [datetime]::UtcNow).TotalSeconds
                )
                if ($remainingSeconds -lt $waitSeconds) {
                    $waitSeconds = [math]::Max(1, [int]$remainingSeconds)
                }
                if ($null -eq $currentSynthProcess) {
                    $backoff = [math]::Pow(2, [math]::Min(5, $restartCount))
                    $waitSeconds = [math]::Min(30, [math]::Max($waitSeconds, $backoff))
                }
                [void](Wait-WithStopCheck -Seconds ([int]$waitSeconds))
            }

            Stop-ProcessTree -Process $currentSynthProcess
            $currentSynthProcess = $null
            Write-State -Event 'rotation_completed' -Data @{
                rotation = $rotationNumber
                workflowId = $entry.id
                stoppedByMarker = (Test-StopRequested)
            }
            Start-Sleep -Seconds 2
            Invoke-OutputPrune -ActiveRunDirectory ''
            $activeRunDirectory = ''
        }
    } finally {
        Stop-ProcessTree -Process $currentSynthProcess
    }

    Write-State -Event 'stop_marker_observed' -Data @{
        stopMarker = $script:ResolvedStopMarker
    }
} catch {
    $safeMessage = ConvertTo-SanitizedMessage `
        -Message $_.Exception.Message `
        -SecretEnvironmentVariables (
            $script:DiagnosticSecretEnvironmentVariables
        )
    if ($ownsMutex -and $script:StatePath) {
        Write-State -Event 'fatal_error' -Data @{
            message = $safeMessage
        }
    }
    throw $safeMessage
} finally {
    if ($ownsMutex -and $script:StatePath) {
        Write-State -Event 'rotator_stopped' -Data @{
            stopMarkerPresent = (
                Test-Path -LiteralPath $script:ResolvedStopMarker
            )
        }
    }
    if ($ownsMutex) {
        try {
            $mutex.ReleaseMutex()
        } catch {
            # The process is already stopping; there is no recovery action.
        }
    }
    $mutex.Dispose()
}
