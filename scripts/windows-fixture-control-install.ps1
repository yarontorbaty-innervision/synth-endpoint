[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9.-]{1,253}$')]
    [string]$PublicHost,

    [Parameter(Mandatory = $true)]
    [string]$CaddyArchivePath,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{128}$')]
    [string]$CaddyArchiveSha512,

    [string]$Root = 'C:\qa\phase0-v3',
    [string]$PythonExecutable = 'C:\qa\phase0-v3\current\venv\Scripts\python.exe',
    [string]$ElectronExecutable = 'C:\qa\electron\electron.exe',
    [string]$DesktopExecutable = (
        Join-Path $env:LOCALAPPDATA (
            'InnervisionDesktop\app-0.3.6\Innervision Desktop.exe'
        )
    ),
    [ValidatePattern('^[A-Za-z0-9._-]{1,64}\\[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$')]
    [string]$TargetUser = "$env:COMPUTERNAME\qaadmin",
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$ControlTaskName = 'Innervision Fixture Control',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$WorkerTaskName = 'Innervision Synth Worker',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$')]
    [string]$OperatorUsername = 'iv-fixture-operator',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$')]
    [string]$CodeRevision = 'unknown',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$AgentVersion = 'unknown',
    [ValidateRange(1280, 7680)]
    [int]$MinDisplayWidth = 1600,
    [ValidateRange(720, 4320)]
    [int]$MinDisplayHeight = 900
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

$controlPort = 8765
$caddyVersion = '2.11.4'
$caddyServiceName = 'InnervisionFixtureCaddy'
$controlRoot = Join-Path $Root 'fixture-control'
$sourceRoot = Join-Path $Root 'current\source\analyzer'
$registryPath = Join-Path $sourceRoot 'analyzer\fixtures\matrix.yaml'
$catalogRoot = Join-Path $Root 'current\catalog'
$outputRoot = Join-Path $Root 'output'
$bundleRoot = Join-Path $outputRoot 'fixture-bundles'
$controlConfig = Join-Path $controlRoot 'control.json'
$credentialPath = Join-Path $controlRoot 'operator-credentials.json'
$caddyRoot = Join-Path $controlRoot 'caddy'
$caddyExecutable = Join-Path $caddyRoot 'caddy.exe'
$caddyConfig = Join-Path $caddyRoot 'Caddyfile'
$caddyData = Join-Path $caddyRoot 'data'
$caddyLog = Join-Path $caddyRoot 'access.json'
$controlLog = Join-Path $controlRoot 'control.log'
$runScript = Join-Path $Root 'current\source\scripts\windows-fixture-control-run.ps1'

function Resolve-RequiredFile {
    param([string]$Path, [string]$Description)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Description is missing."
    }
    return (Resolve-Path -LiteralPath $Path).Path
}

function Resolve-RequiredDirectory {
    param([string]$Path, [string]$Description)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "$Description is missing."
    }
    return (Resolve-Path -LiteralPath $Path).Path
}

function New-StrongPassword {
    $alphabet = (
        'ABCDEFGHJKLMNPQRSTUVWXYZ' +
        'abcdefghijkmnopqrstuvwxyz' +
        '23456789' +
        '!@#%+=_-'
    ).ToCharArray()
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $generator.GetBytes($bytes)
    } finally {
        $generator.Dispose()
    }
    $characters = for ($index = 0; $index -lt $bytes.Length; $index += 1) {
        $alphabet[$bytes[$index] % $alphabet.Length]
    }
    return (-join $characters)
}

function Set-RestrictedAcl {
    param([string]$Path)
    & icacls.exe $Path '/inheritance:r' 1>$null
    if ($LASTEXITCODE -ne 0) { throw 'Could not disable credential inheritance.' }
    & icacls.exe $Path '/grant:r' 'SYSTEM:(F)' 'BUILTIN\Administrators:(F)' `
        "$TargetUser`:(R)" 1>$null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict credential access.' }
}

function Get-CaddyPasswordHash {
    param([string]$Plaintext)

    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $caddyExecutable
    $startInfo.Arguments = 'hash-password --algorithm argon2id'
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    try {
        if (-not $process.Start()) { throw 'Could not start Caddy password hashing.' }
        $inputBytes = [System.Text.Encoding]::ASCII.GetBytes($Plaintext + "`n")
        $process.StandardInput.BaseStream.Write($inputBytes, 0, $inputBytes.Length)
        $process.StandardInput.BaseStream.Flush()
        $process.StandardInput.Close()
        $output = $process.StandardOutput.ReadToEnd().Trim()
        $errorOutput = $process.StandardError.ReadToEnd()
        $process.WaitForExit()
        if ($process.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($output)) {
            throw "Caddy password hashing failed: $errorOutput"
        }
        return $output
    } finally {
        $process.Dispose()
    }
}

$principal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Fixture-control installation requires an elevated administrator session.'
}

$resolvedArchive = Resolve-RequiredFile $CaddyArchivePath 'Caddy archive'
$resolvedPython = Resolve-RequiredFile $PythonExecutable 'Worker Python interpreter'
$resolvedElectron = Resolve-RequiredFile $ElectronExecutable 'Electron executable'
$resolvedDesktop = Resolve-RequiredFile $DesktopExecutable 'Desktop Agent executable'
$desktopAppDataRoot = (Get-Item -LiteralPath $resolvedDesktop).Directory.Parent.Parent.Parent.FullName
$desktopRecordingsRoot = Join-Path $desktopAppDataRoot (
    'Roaming\Innervision Desktop\innervision-capture\recordings'
)
$resolvedSource = Resolve-RequiredDirectory $sourceRoot 'Analyzer source root'
$resolvedCatalog = Resolve-RequiredDirectory $catalogRoot 'Verified catalog root'
$resolvedRegistry = Resolve-RequiredFile $registryPath 'Fixture registry'
$resolvedRunScript = Resolve-RequiredFile $runScript 'Fixture-control launcher'

$actualHash = (Get-FileHash -LiteralPath $resolvedArchive -Algorithm SHA512).Hash
if (-not $actualHash.Equals(
    $CaddyArchiveSha512,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Caddy archive SHA-512 does not match the pinned release checksum.'
}

[System.IO.Directory]::CreateDirectory($controlRoot) | Out-Null
[System.IO.Directory]::CreateDirectory($bundleRoot) | Out-Null
[System.IO.Directory]::CreateDirectory($caddyRoot) | Out-Null
[System.IO.Directory]::CreateDirectory($caddyData) | Out-Null

$runningCaddyService = Get-Service -Name $caddyServiceName -ErrorAction SilentlyContinue
if ($null -ne $runningCaddyService) {
    Stop-Service -Name $caddyServiceName -Force -ErrorAction Stop
}

$temporaryExtract = Join-Path $controlRoot ('.caddy-' + [guid]::NewGuid().ToString('N'))
try {
    Expand-Archive -LiteralPath $resolvedArchive -DestinationPath $temporaryExtract
    $caddyCandidates = @(Get-ChildItem -LiteralPath $temporaryExtract -Recurse -File |
        Where-Object { $_.Name -eq 'caddy.exe' })
    if ($caddyCandidates.Count -ne 1) {
        throw 'Pinned Caddy archive did not contain exactly one executable.'
    }
    Copy-Item -LiteralPath $caddyCandidates[0].FullName -Destination $caddyExecutable -Force
} finally {
    if (Test-Path -LiteralPath $temporaryExtract) {
        Remove-Item -LiteralPath $temporaryExtract -Recurse -Force
    }
}

$operatorPassword = New-StrongPassword
$passwordHash = Get-CaddyPasswordHash -Plaintext $operatorPassword

$publicOrigin = "https://$PublicHost"
$controlPayload = [ordered]@{
    format = 'innervision-synth-fixture-control/v1'
    registry_path = $resolvedRegistry
    catalog_root = $resolvedCatalog
    output_root = [System.IO.Path]::GetFullPath($outputRoot)
    bundle_root = [System.IO.Path]::GetFullPath($bundleRoot)
    electron_executable = $resolvedElectron
    desktop_executable = $resolvedDesktop
    desktop_recordings_root = [System.IO.Path]::GetFullPath($desktopRecordingsRoot)
    target_environment = 'stage'
    public_origin = $publicOrigin
    worker_task_name = $WorkerTaskName
    code_revision = $CodeRevision
    agent_version = $AgentVersion
    bind_host = '127.0.0.1'
    bind_port = $controlPort
    min_display_width = $MinDisplayWidth
    min_display_height = $MinDisplayHeight
}
[System.IO.File]::WriteAllText(
    $controlConfig,
    ($controlPayload | ConvertTo-Json -Depth 4),
    (New-Object System.Text.UTF8Encoding($false))
)

$credentialPayload = [ordered]@{
    format = 'innervision-synth-fixture-operator-credential/v1'
    url = $publicOrigin
    username = $OperatorUsername
    password = $operatorPassword
    generated_at = [datetime]::UtcNow.ToString('o')
}
[System.IO.File]::WriteAllText(
    $credentialPath,
    ($credentialPayload | ConvertTo-Json),
    (New-Object System.Text.UTF8Encoding($false))
)
Set-RestrictedAcl -Path $credentialPath

$caddyfileText = @"
{
    admin 127.0.0.1:2019
}

$PublicHost {
    log {
        output file $($caddyLog.Replace('\', '/'))
        format json
    }
    encode zstd gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "no-referrer"
        -Server
    }
    basic_auth argon2id {
        $OperatorUsername $passwordHash
    }
    reverse_proxy 127.0.0.1:$controlPort
}
"@
[System.IO.File]::WriteAllText(
    $caddyConfig,
    $caddyfileText,
    (New-Object System.Text.UTF8Encoding($false))
)

$powerShellExecutable = (Get-Command powershell.exe -ErrorAction Stop).Source
$taskArguments = @(
    '-NoLogo',
    '-NoProfile',
    '-NonInteractive',
    '-ExecutionPolicy', 'Bypass',
    '-File', ('"' + $resolvedRunScript + '"'),
    '-PythonExecutable', ('"' + $resolvedPython + '"'),
    '-SourceRoot', ('"' + $resolvedSource + '"'),
    '-ConfigPath', ('"' + $controlConfig + '"'),
    '-LogPath', ('"' + $controlLog + '"')
) -join ' '
$existingControlTask = Get-ScheduledTask -TaskPath '\' -TaskName $ControlTaskName `
    -ErrorAction SilentlyContinue
if ($null -ne $existingControlTask) {
    Stop-ScheduledTask -TaskPath '\' -TaskName $ControlTaskName `
        -ErrorAction SilentlyContinue
}
$controlListeners = @(Get-NetTCPConnection -State Listen -LocalPort $controlPort `
    -ErrorAction SilentlyContinue)
foreach ($listener in $controlListeners) {
    $listenerProcess = Get-CimInstance Win32_Process -Filter (
        'ProcessId = ' + [string]$listener.OwningProcess
    )
    if (
        $null -eq $listenerProcess -or
        $listenerProcess.Name -notmatch '^python(?:\.exe)?$' -or
        $listenerProcess.CommandLine.IndexOf(
            'analyzer.fixtures.control',
            [System.StringComparison]::OrdinalIgnoreCase
        ) -lt 0 -or
        $listenerProcess.CommandLine.IndexOf(
            $controlConfig,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -lt 0
    ) {
        throw 'Control port is owned by an unexpected process.'
    }
}
$controlProcesses = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '^python(?:\.exe)?$' -and
    $null -ne $_.CommandLine -and
    $_.CommandLine.IndexOf(
        'analyzer.fixtures.control',
        [System.StringComparison]::OrdinalIgnoreCase
    ) -ge 0 -and
    $_.CommandLine.IndexOf(
        $controlConfig,
        [System.StringComparison]::OrdinalIgnoreCase
    ) -ge 0
})
foreach ($controlProcess in $controlProcesses) {
    Stop-Process -Id $controlProcess.ProcessId -Force
}
$controlAction = New-ScheduledTaskAction `
    -Execute $powerShellExecutable `
    -Argument $taskArguments `
    -WorkingDirectory $resolvedSource
$controlTrigger = New-ScheduledTaskTrigger -AtLogOn -User $TargetUser
$controlPrincipal = New-ScheduledTaskPrincipal `
    -UserId $TargetUser `
    -LogonType Interactive `
    -RunLevel Limited
$controlSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([timespan]::Zero) `
    -MultipleInstances IgnoreNew `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1)
$controlTask = New-ScheduledTask `
    -Action $controlAction `
    -Trigger $controlTrigger `
    -Principal $controlPrincipal `
    -Settings $controlSettings `
    -Description 'Loopback-only workflow fixture operator control plane.'
Register-ScheduledTask -TaskPath '\' -TaskName $ControlTaskName `
    -InputObject $controlTask -Force | Out-Null
Start-ScheduledTask -TaskPath '\' -TaskName $ControlTaskName

$deadline = [datetime]::UtcNow.AddSeconds(30)
do {
    Start-Sleep -Milliseconds 500
    try {
        $healthResponse = Invoke-WebRequest `
            -UseBasicParsing `
            -Uri "http://127.0.0.1:$controlPort/healthz" `
            -TimeoutSec 2
        $controlReady = [int]$healthResponse.StatusCode -eq 200
    } catch {
        $controlReady = $false
    }
} while (-not $controlReady -and [datetime]::UtcNow -lt $deadline)
if (-not $controlReady) { throw 'Fixture control plane did not bind its loopback port.' }

& $caddyExecutable 'validate' '--config' $caddyConfig '--adapter' 'caddyfile'
if ($LASTEXITCODE -ne 0) { throw 'Caddy configuration validation failed.' }

$existingService = Get-Service -Name $caddyServiceName -ErrorAction SilentlyContinue
if ($null -ne $existingService) {
    Stop-Service -Name $caddyServiceName -Force -ErrorAction SilentlyContinue
    & sc.exe delete $caddyServiceName 1>$null
    if ($LASTEXITCODE -notin @(0, 1060)) { throw 'Could not replace the Caddy service.' }
    Start-Sleep -Seconds 1
}
$caddyCommand = (
    '"' + $caddyExecutable + '" run --environ --config "' +
    $caddyConfig + '" --adapter caddyfile'
)
& sc.exe create $caddyServiceName `
    'binPath=' $caddyCommand `
    'start=' 'auto' `
    'DisplayName=' 'Innervision Fixture TLS Proxy' 1>$null
if ($LASTEXITCODE -ne 0) { throw 'Could not create the Caddy service.' }
& sc.exe failure $caddyServiceName `
    'reset=' '86400' `
    'actions=' 'restart/5000' 1>$null
& sc.exe start $caddyServiceName 1>$null
if ($LASTEXITCODE -notin @(0, 1056)) { throw 'Could not start the Caddy service.' }

foreach ($port in @(80, 443)) {
    $ruleName = "Innervision Fixture HTTPS $port"
    Remove-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
    New-NetFirewallRule `
        -DisplayName $ruleName `
        -Direction Inbound `
        -Action Allow `
        -Protocol TCP `
        -LocalPort $port `
        -Profile Any | Out-Null
}

[ordered]@{
    status = 'installed'
    caddy_version = $caddyVersion
    public_url = $publicOrigin
    control_bind = "127.0.0.1:$controlPort"
    control_task = $ControlTaskName
    caddy_service = $caddyServiceName
    credential_path = $credentialPath
    username = $OperatorUsername
    password = $operatorPassword
} | ConvertTo-Json -Compress
