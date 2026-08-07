[CmdletBinding()]
param(
    [string]$CatalogRoot = 'C:\qa\synth-catalog',
    [string]$ManifestPath = '',
    [string]$ElectronExe = $env:SYNTH_ELECTRON_EXE,
    [string]$OutputRoot = '',
    [string]$DesktopExe = (
        Join-Path $env:LOCALAPPDATA (
            'InnervisionDesktop\app-0.3.5\Innervision Desktop.exe'
        )
    ),
    [string]$RequiredDesktopVersion = '0.3.5',
    [ValidateRange(5, 10)]
    [int]$MinRotationMinutes = 5,
    [ValidateRange(5, 10)]
    [int]$MaxRotationMinutes = 10,
    [ValidateRange(0, 2147483647)]
    [int]$RotationSeed = 0,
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
        [string]$StandardErrorPath
    )

    $argumentLine = (
        $Arguments |
            ForEach-Object { ConvertTo-ProcessArgument -Value ([string]$_) }
    ) -join ' '

    # Synth playback is fully local and deterministic. Remove inherited
    # credentials before spawning so the child cannot accidentally consume or
    # print a secret even if its logging changes later.
    $sensitiveVariables = @(
        Get-ChildItem Env: |
            Where-Object {
                $_.Name -match '(?i)(api.?key|credential|password|secret|token)'
            }
    )
    $savedVariables = @{}
    foreach ($variable in $sensitiveVariables) {
        $savedVariables[$variable.Name] = $variable.Value
        Remove-Item -LiteralPath ("Env:{0}" -f $variable.Name) -ErrorAction SilentlyContinue
    }

    try {
        return Start-Process `
            -FilePath $FilePath `
            -ArgumentList $argumentLine `
            -WorkingDirectory $WorkingDirectory `
            -PassThru `
            -RedirectStandardOutput $StandardOutputPath `
            -RedirectStandardError $StandardErrorPath
    } finally {
        foreach ($name in $savedVariables.Keys) {
            Set-Item -LiteralPath ("Env:{0}" -f $name) -Value $savedVariables[$name]
        }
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

function Test-VersionMatch {
    param(
        [string]$Actual,
        [string]$Required
    )

    if ([string]::IsNullOrWhiteSpace($Actual)) {
        return $false
    }
    return (
        $Actual -eq $Required -or
        $Actual.StartsWith($Required + '.') -or
        $Actual.StartsWith($Required + '+') -or
        $Actual.StartsWith($Required + '-')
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
    $matches = (
        (Test-VersionMatch -Actual $versionInfo.ProductVersion -Required $RequiredVersion) -or
        (Test-VersionMatch -Actual $versionInfo.FileVersion -Required $RequiredVersion)
    )
    if (-not $matches) {
        throw (
            "Innervision Desktop $RequiredVersion is required; executable metadata reports " +
            "product=$($versionInfo.ProductVersion), file=$($versionInfo.FileVersion)."
        )
    }
}

function Find-DesktopProcess {
    param([string]$Path)

    $processName = [System.IO.Path]::GetFileNameWithoutExtension($Path)
    foreach ($process in @(Get-Process -Name $processName -ErrorAction SilentlyContinue)) {
        try {
            if ($process.Path -and $process.Path.Equals(
                $Path,
                [System.StringComparison]::OrdinalIgnoreCase
            )) {
                return $process
            }
        } catch {
            continue
        }
    }
    return $null
}

function Ensure-DesktopProcess {
    param(
        [System.Diagnostics.Process]$TrackedProcess,
        [string]$Path
    )

    if (Test-ProcessAlive -Process $TrackedProcess) {
        return $TrackedProcess
    }
    $existing = Find-DesktopProcess -Path $Path
    if ($null -ne $existing) {
        return $existing
    }
    $workingDirectory = Split-Path -Parent $Path
    return Start-Process -FilePath $Path -WorkingDirectory $workingDirectory -PassThru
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

function Resolve-CatalogEntries {
    param(
        [object]$Manifest,
        [string]$ResolvedCatalogRoot,
        [bool]$ValidateHashes
    )

    if ($Manifest.catalog_format -ne 'innervision-static-variation-catalog/v1') {
        throw "Unsupported catalog format: $($Manifest.catalog_format)"
    }
    if (-not $Manifest.materialized_apps) {
        throw 'The catalog has no app sources. Generate it with --apps.'
    }

    $resolvedEntries = New-Object System.Collections.ArrayList
    $seenIds = @{}
    $seenAppPaths = @{}
    foreach ($entry in @($Manifest.entries)) {
        if ([string]::IsNullOrWhiteSpace([string]$entry.app_path)) {
            continue
        }
        if ($seenIds.ContainsKey([string]$entry.id)) {
            throw "Catalog contains duplicate entry ID $($entry.id)."
        }
        $appPath = [System.IO.Path]::GetFullPath(
            (Join-Path $ResolvedCatalogRoot ([string]$entry.app_path))
        )
        $workflowPath = [System.IO.Path]::GetFullPath(
            (Join-Path $ResolvedCatalogRoot ([string]$entry.workflow_path))
        )
        if (-not $appPath.StartsWith(
            $ResolvedCatalogRoot + '\',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Catalog app path escapes the catalog root for entry $($entry.id)."
        }
        if (-not $workflowPath.StartsWith(
            $ResolvedCatalogRoot + '\',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Catalog workflow path escapes the catalog root for entry $($entry.id)."
        }
        if ($seenAppPaths.ContainsKey($appPath)) {
            throw "Catalog contains duplicate app path for entry $($entry.id)."
        }
        $seenIds[[string]$entry.id] = $true
        $seenAppPaths[$appPath] = $true
        if (-not (Test-Path -LiteralPath (Join-Path $appPath 'package.json') -PathType Leaf)) {
            throw "Generated app source is missing for entry $($entry.id)."
        }
        if (-not (Test-Path -LiteralPath $workflowPath -PathType Leaf)) {
            throw "Workflow is missing for entry $($entry.id)."
        }

        if ($ValidateHashes) {
            $workflowHash = (
                Get-FileHash -LiteralPath $workflowPath -Algorithm SHA256
            ).Hash.ToLowerInvariant()
            if ($workflowHash -ne [string]$entry.workflow_sha256) {
                throw "Workflow hash mismatch for entry $($entry.id)."
            }
            if (-not [string]::IsNullOrWhiteSpace([string]$entry.app_sha256)) {
                $appHash = Get-TreeSha256 -Path $appPath
                if ($appHash -ne [string]$entry.app_sha256) {
                    throw "App source hash mismatch for entry $($entry.id)."
                }
            }
        }

        [void]$resolvedEntries.Add([pscustomobject]@{
            id = [string]$entry.id
            index = [int]$entry.index
            name = [string]$entry.name
            appPath = $appPath
            workflowPath = $workflowPath
            workflowSha256 = [string]$entry.workflow_sha256
        })
    }
    if ($resolvedEntries.Count -eq 0) {
        throw 'The catalog manifest contains no runnable app entries.'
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
if (-not (Test-Path -LiteralPath $CatalogRoot -PathType Container)) {
    throw "Catalog root does not exist: $CatalogRoot"
}

$script:ResolvedCatalogRoot = (Resolve-Path -LiteralPath $CatalogRoot).Path.TrimEnd('\')
if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $script:ResolvedCatalogRoot 'manifest.json'
}
if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    throw "Catalog manifest does not exist: $ManifestPath"
}
$resolvedManifestPath = (Resolve-Path -LiteralPath $ManifestPath).Path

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
    if (-not (Get-Process explorer -ErrorAction SilentlyContinue)) {
        throw (
            'No interactive Windows Explorer session exists. Run the rotator ' +
            'from an interactive auto-logon session.'
        )
    }

    $script:ResolvedElectronExe = Resolve-ElectronExecutable `
        -RequestedPath $ElectronExe `
        -ResolvedCatalogRoot $script:ResolvedCatalogRoot
    $resolvedDesktopExe = [System.IO.Path]::GetFullPath($DesktopExe)
    Assert-DesktopExecutable `
        -Path $resolvedDesktopExe `
        -RequiredVersion $RequiredDesktopVersion

    $manifest = (
        Get-Content -LiteralPath $resolvedManifestPath -Raw -Encoding UTF8 |
            ConvertFrom-Json
    )
    $entries = @(
        Resolve-CatalogEntries `
            -Manifest $manifest `
            -ResolvedCatalogRoot $script:ResolvedCatalogRoot `
            -ValidateHashes:(-not $SkipHashValidation.IsPresent)
    )

    $staleCount = Stop-StaleCatalogProcesses `
        -ResolvedElectronExe $script:ResolvedElectronExe `
        -ResolvedCatalogRoot $script:ResolvedCatalogRoot
    Write-State -Event 'catalog_loaded' -Data @{
        catalogSha256 = [string]$manifest.catalog_sha256
        entryCount = $entries.Count
        staleProcessTreesStopped = $staleCount
        hashValidation = -not $SkipHashValidation.IsPresent
    }

    $actualRotationSeed = $RotationSeed
    if ($actualRotationSeed -eq 0) {
        $actualRotationSeed = [int](
            ([long][Environment]::TickCount -bxor [long]$PID) -band 0x7fffffff
        )
        if ($actualRotationSeed -eq 0) {
            $actualRotationSeed = 1
        }
    }
    $random = New-Object System.Random -ArgumentList $actualRotationSeed
    Write-State -Event 'rotator_started' -Data @{
        rotationSeed = $actualRotationSeed
        minimumRotationMinutes = $MinRotationMinutes
        maximumRotationMinutes = $MaxRotationMinutes
        recentHistoryCount = $RecentHistoryCount
        heartbeatSeconds = $HeartbeatSeconds
        retentionDays = $RetentionDays
        maximumOutputGB = $MaxOutputGB
    }
    $effectiveHistoryCount = [math]::Min(
        $RecentHistoryCount,
        [math]::Max(0, $entries.Count - 1)
    )
    $recentIds = New-Object System.Collections.ArrayList
    $desktopProcess = $null
    $currentSynthProcess = $null
    $activeRunDirectory = ''
    $nextPruneAt = [datetime]::UtcNow
    $rotationNumber = 0

    try {
        while (-not (Test-StopRequested)) {
            $candidates = @(
                $entries |
                    Where-Object { -not $recentIds.Contains($_.id) }
            )
            while ($candidates.Count -eq 0 -and $recentIds.Count -gt 0) {
                $recentIds.RemoveAt(0)
                $candidates = @(
                    $entries |
                        Where-Object { -not $recentIds.Contains($_.id) }
                )
            }
            $entry = $candidates[$random.Next(0, $candidates.Count)]
            [void]$recentIds.Add($entry.id)
            while ($recentIds.Count -gt $effectiveHistoryCount) {
                $recentIds.RemoveAt(0)
            }

            $rotationNumber += 1
            $rotationMinutes = if ($MinRotationMinutes -eq $MaxRotationMinutes) {
                $MinRotationMinutes
            } else {
                $random.Next($MinRotationMinutes, $MaxRotationMinutes + 1)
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
                        -Path $resolvedDesktopExe
                    if ($previousDesktopId -ne $desktopProcess.Id) {
                        Write-State -Event 'desktop_started' -Data @{
                            processId = $desktopProcess.Id
                            requiredVersion = $RequiredDesktopVersion
                        }
                    }
                } catch {
                    Write-State -Event 'desktop_restart_failed' -Data @{
                        message = $_.Exception.Message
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
                        '--playback-mode', 'deterministic',
                        '--provider', 'local',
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
                    try {
                        $currentSynthProcess = Start-SynthProcess `
                            -FilePath $script:ResolvedElectronExe `
                            -WorkingDirectory $entry.appPath `
                            -Arguments $arguments `
                            -StandardOutputPath $stdout `
                            -StandardErrorPath $stderr
                        $currentStdoutPath = $stdout
                        $currentSynthStartedAt = [datetime]::UtcNow
                        Write-State -Event 'synth_started' -Data @{
                            workflowId = $entry.id
                            processId = $currentSynthProcess.Id
                            restart = $restartCount
                            playbackMode = 'deterministic'
                            behaviorProfile = 'normal'
                            distractionFrequency = $DistractionFrequency
                        }
                    } catch {
                        Write-State -Event 'synth_start_failed' -Data @{
                            workflowId = $entry.id
                            restart = $restartCount
                            message = $_.Exception.Message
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
    if ($ownsMutex -and $script:StatePath) {
        Write-State -Event 'fatal_error' -Data @{
            message = $_.Exception.Message
        }
    }
    throw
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
