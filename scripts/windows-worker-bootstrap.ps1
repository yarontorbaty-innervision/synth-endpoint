[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$SourceArchivePath,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{64}$')]
    [string]$SourceArchiveSha256,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$CatalogArchivePath,

    [Parameter(Mandatory = $true)]
    [ValidatePattern('(?i)^[0-9a-f]{64}$')]
    [string]$CatalogArchiveSha256,

    [string]$Root = 'C:\qa\phase0-v3',
    [string]$PythonExecutable = 'C:\Python312\python.exe',

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ElectronExecutable,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$DesktopExecutable,

    [ValidatePattern('^[A-Za-z0-9._-]{1,64}\\[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$')]
    [string]$TargetUser = "$env:COMPUTERNAME\qaadmin",

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$TaskName = 'Innervision Synth Worker',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$DisplayRecoveryTaskName = 'Innervision Display Recovery',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$FullscreenTaskName = 'Innervision Synth Fullscreen',

    [ValidateRange(0, 4096)]
    [int]$FullscreenCropBottomPixels = 200,

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$OldTaskName = 'InnervisionSynth24x7',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$TargetEnvironment = 'stage'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

$runtimePackages = @(
    'click',
    'httpx',
    'numpy',
    'opencv-python',
    'pillow',
    'pydantic',
    'pyautogui',
    'pynput',
    'pyyaml'
)
$runtimeScriptNames = @(
    'windows-worker-run.ps1',
    'windows-worker-register.ps1',
    'windows-worker-bootstrap.ps1',
    'windows-worker-rollback.ps1',
    'windows-worker-qualify.ps1',
    'windows-worker-qualify-launch.ps1',
    'windows-synth-fullscreen.ps1'
)
$setupSchema = 'innervision-phase0-windows-setup/v1'
$oldTaskPath = '\'
$workerTriggerDelaySeconds = 30
$maximumArchiveEntries = 100000
$maximumArchiveBytes = 16GB

function Test-ContainedPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Parent
    )

    $resolvedPath = [System.IO.Path]::GetFullPath($Path)
    $resolvedParent = [System.IO.Path]::GetFullPath($Parent)
    $separator = [System.IO.Path]::DirectorySeparatorChar
    $prefix = $resolvedParent.TrimEnd($separator) + $separator
    return (
        $resolvedPath.Equals(
            $resolvedParent,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        $resolvedPath.StartsWith(
            $prefix,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
}

function Assert-NotReparsePoint {
    param(
        [Parameter(Mandatory = $true)]
        [System.IO.FileSystemInfo]$Item,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    if (
        ($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw "$Description cannot be a symbolic link or reparse point."
    }
}

function Resolve-RequiredFile {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Description,
        [string]$RequiredExtension = ''
    )

    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "$Description is required."
    }
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.PSIsContainer) {
        throw "$Description does not exist."
    }
    Assert-NotReparsePoint -Item $item -Description $Description
    if (
        -not [string]::IsNullOrWhiteSpace($RequiredExtension) -and
        -not $item.Extension.Equals(
            $RequiredExtension,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    ) {
        throw "$Description must be a $RequiredExtension file."
    }
    return $item.FullName
}

function Assert-NoReparseComponents {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $pathRoot = [System.IO.Path]::GetPathRoot($fullPath)
    $relativePath = $fullPath.Substring($pathRoot.Length)
    $currentPath = $pathRoot
    foreach ($segment in $relativePath.Split(
        [System.IO.Path]::DirectorySeparatorChar
    )) {
        if ([string]::IsNullOrWhiteSpace($segment)) {
            continue
        }
        $currentPath = Join-Path $currentPath $segment
        $item = Get-Item `
            -LiteralPath $currentPath `
            -Force `
            -ErrorAction SilentlyContinue
        if ($null -ne $item) {
            Assert-NotReparsePoint -Item $item -Description $Description
        }
    }
}

function Initialize-InstallRoot {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (
        [string]::IsNullOrWhiteSpace($Path) -or
        -not [System.IO.Path]::IsPathRooted($Path)
    ) {
        throw 'Install root must be an absolute local path.'
    }
    $fullPath = [System.IO.Path]::GetFullPath($Path)
    if ($fullPath.StartsWith('\\')) {
        throw 'Install root must be on a local drive.'
    }
    $driveRoot = [System.IO.Path]::GetPathRoot($fullPath)
    if (
        $fullPath.TrimEnd('\').Equals(
            $driveRoot.TrimEnd('\'),
            [System.StringComparison]::OrdinalIgnoreCase
        )
    ) {
        throw 'Install root cannot be a drive root.'
    }
    if ($fullPath.Substring($driveRoot.Length).Contains(':')) {
        throw 'Install root cannot contain an alternate data stream.'
    }

    Assert-NoReparseComponents -Path $fullPath -Description 'Install root'
    if (Test-Path -LiteralPath $fullPath) {
        if (-not (Test-Path -LiteralPath $fullPath -PathType Container)) {
            throw 'Install root exists but is not a directory.'
        }
    } else {
        New-Item -ItemType Directory -Force -Path $fullPath | Out-Null
    }
    Assert-NoReparseComponents -Path $fullPath -Description 'Install root'
    return (Resolve-Path -LiteralPath $fullPath).Path
}

function Assert-Administrator {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole(
        [System.Security.Principal.WindowsBuiltInRole]::Administrator
    )) {
        throw 'Administrator privileges are required.'
    }
}

function ConvertTo-SafeFailureReason {
    param([Parameter(Mandatory = $true)][string]$Message)

    $sanitized = $Message
    $sanitized = $sanitized -replace '(?i)\bhttps?://[^\s''"<>]+', '[REDACTED_URI]'
    $sanitized = $sanitized -replace (
        '(?i)\b(api.?key|token|password|secret|authorization|credential)' +
        '\s*[:=]\s*[^\s,;]+'
    ), '$1=[REDACTED]'
    $sanitized = $sanitized -replace '[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]', ''
    $sanitized = ($sanitized -replace '[\r\n]+', ' ').Trim()
    if ([string]::IsNullOrWhiteSpace($sanitized)) {
        return 'Operation failed without a diagnostic message.'
    }
    return $sanitized.Substring(0, [math]::Min(512, $sanitized.Length))
}

function Resolve-LocalTargetUser {
    param([Parameter(Mandatory = $true)][string]$UserName)

    try {
        $account = New-Object System.Security.Principal.NTAccount($UserName)
        $sid = $account.Translate(
            [System.Security.Principal.SecurityIdentifier]
        )
        $canonicalAccount = $sid.Translate(
            [System.Security.Principal.NTAccount]
        ).Value
    } catch {
        throw 'Target user could not be resolved.'
    }
    $localPrefix = $env:COMPUTERNAME + '\'
    if (-not $canonicalAccount.StartsWith(
        $localPrefix,
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw 'Target user must be a local machine account.'
    }
    return [pscustomobject]@{
        Name = $canonicalAccount
        Sid = $sid
        SidValue = $sid.Value
    }
}

function Assert-ArchiveHash {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$ExpectedSha256,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if (-not $actual.Equals(
        $ExpectedSha256,
        [System.StringComparison]::OrdinalIgnoreCase
    )) {
        throw "$Description SHA-256 verification failed."
    }
    return $actual.ToLowerInvariant()
}

function Assert-SafeZipEntryName {
    param([Parameter(Mandatory = $true)][string]$EntryName)

    if ([string]::IsNullOrWhiteSpace($EntryName)) {
        throw 'ZIP archive contains an empty entry name.'
    }
    $normalized = $EntryName.Replace('/', '\')
    if (
        $normalized.StartsWith('\') -or
        [System.IO.Path]::IsPathRooted($normalized)
    ) {
        throw 'ZIP archive contains an absolute entry path.'
    }
    $trimmed = $normalized.TrimEnd('\')
    if ([string]::IsNullOrWhiteSpace($trimmed)) {
        throw 'ZIP archive contains an invalid root entry.'
    }
    foreach ($segment in $trimmed.Split('\')) {
        if (
            [string]::IsNullOrWhiteSpace($segment) -or
            $segment -eq '.' -or
            $segment -eq '..'
        ) {
            throw 'ZIP archive contains a traversal entry.'
        }
        if (
            $segment.EndsWith('.') -or
            $segment.EndsWith(' ') -or
            $segment.IndexOfAny(
                [System.IO.Path]::GetInvalidFileNameChars()
            ) -ge 0
        ) {
            throw 'ZIP archive contains an invalid Windows path.'
        }
        $deviceName = $segment.Split('.')[0]
        if ($deviceName -match '(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') {
            throw 'ZIP archive contains a reserved Windows device name.'
        }
    }
    return $trimmed
}

function Expand-SafeZip {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ArchivePath,
        [Parameter(Mandatory = $true)]
        [string]$Destination,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    if (Test-Path -LiteralPath $Destination) {
        throw "$Description extraction destination already exists."
    }
    New-Item -ItemType Directory -Path $Destination | Out-Null
    $destinationRoot = (Resolve-Path -LiteralPath $Destination).Path
    $seenPaths = New-Object 'System.Collections.Generic.HashSet[string]' (
        [System.StringComparer]::OrdinalIgnoreCase
    )
    $archive = $null
    try {
        $archive = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
        if ($archive.Entries.Count -gt $maximumArchiveEntries) {
            throw "$Description contains too many ZIP entries."
        }
        [long]$expandedBytes = 0
        foreach ($entry in $archive.Entries) {
            $relativePath = Assert-SafeZipEntryName -EntryName $entry.FullName
            $externalAttributes = [System.BitConverter]::ToUInt32(
                [System.BitConverter]::GetBytes(
                    [int]$entry.ExternalAttributes
                ),
                0
            )
            $unixFileType = ($externalAttributes -shr 16) -band 0xF000
            if ($unixFileType -eq 0xA000) {
                throw "$Description contains a symbolic link."
            }
            if (
                ($externalAttributes -band [uint32](
                    [System.IO.FileAttributes]::ReparsePoint
                )) -ne 0
            ) {
                throw "$Description contains a reparse point."
            }
            if (-not $seenPaths.Add($relativePath)) {
                throw "$Description contains duplicate ZIP paths."
            }
            if ($entry.Length -lt 0) {
                throw "$Description contains an invalid ZIP entry length."
            }
            if ($expandedBytes -gt ($maximumArchiveBytes - $entry.Length)) {
                throw "$Description expands beyond the permitted size."
            }
            $expandedBytes += $entry.Length

            $destinationPath = [System.IO.Path]::GetFullPath(
                (Join-Path $destinationRoot $relativePath)
            )
            if (-not (Test-ContainedPath `
                -Path $destinationPath `
                -Parent $destinationRoot
            )) {
                throw "$Description contains a path outside its destination."
            }
            $isDirectory = (
                $entry.FullName.EndsWith('/') -or
                $entry.FullName.EndsWith('\') -or
                [string]::IsNullOrEmpty($entry.Name)
            )
            if ($isDirectory) {
                New-Item `
                    -ItemType Directory `
                    -Force `
                    -Path $destinationPath |
                        Out-Null
                continue
            }

            $parent = Split-Path -Parent $destinationPath
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
            $input = $null
            $output = $null
            try {
                $input = $entry.Open()
                $output = New-Object System.IO.FileStream(
                    $destinationPath,
                    [System.IO.FileMode]::CreateNew,
                    [System.IO.FileAccess]::Write,
                    [System.IO.FileShare]::None
                )
                $input.CopyTo($output)
            } finally {
                if ($null -ne $output) {
                    $output.Dispose()
                }
                if ($null -ne $input) {
                    $input.Dispose()
                }
            }
        }
    } finally {
        if ($null -ne $archive) {
            $archive.Dispose()
        }
    }
    Assert-NoReparseComponents -Path $destinationRoot -Description $Description
}

function Get-SourceRepositoryRoot {
    param([Parameter(Mandatory = $true)][string]$ExtractedRoot)

    $candidatePaths = New-Object 'System.Collections.Generic.HashSet[string]' (
        [System.StringComparer]::OrdinalIgnoreCase
    )
    $pyprojects = Get-ChildItem `
        -LiteralPath $ExtractedRoot `
        -Filter 'pyproject.toml' `
        -File `
        -Force `
        -Recurse
    foreach ($pyproject in $pyprojects) {
        if (-not $pyproject.Directory.Name.Equals(
            'analyzer',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            continue
        }
        $repositoryRoot = $pyproject.Directory.Parent.FullName
        $requiredPaths = @(
            (Join-Path $repositoryRoot 'analyzer\analyzer\worker.py'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-run.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-register.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-bootstrap.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-rollback.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-qualify.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-worker-qualify-launch.ps1'),
            (Join-Path $repositoryRoot 'scripts\windows-synth-fullscreen.ps1'),
            (Join-Path $repositoryRoot 'scripts\summarize-worker-soak.py')
        )
        $complete = $true
        foreach ($requiredPath in $requiredPaths) {
            if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
                $complete = $false
                break
            }
        }
        if ($complete) {
            [void]$candidatePaths.Add($repositoryRoot)
        }
    }
    if ($candidatePaths.Count -ne 1) {
        throw 'Source archive must contain exactly one complete repository root.'
    }
    return @($candidatePaths)[0]
}

function Get-CatalogArchiveRoot {
    param([Parameter(Mandatory = $true)][string]$ExtractedRoot)

    $candidatePaths = New-Object 'System.Collections.Generic.HashSet[string]' (
        [System.StringComparer]::OrdinalIgnoreCase
    )
    $manifests = Get-ChildItem `
        -LiteralPath $ExtractedRoot `
        -Filter 'manifest.json' `
        -File `
        -Force `
        -Recurse
    foreach ($manifest in $manifests) {
        try {
            $document = [System.IO.File]::ReadAllText($manifest.FullName) |
                ConvertFrom-Json
        } catch {
            continue
        }
        if ($null -eq $document) {
            continue
        }
        $catalogFormatProperty = $document.PSObject.Properties[
            'catalog_format'
        ]
        $materializedProperty = $document.PSObject.Properties[
            'materialized_apps'
        ]
        if (
            $null -ne $catalogFormatProperty -and
            $catalogFormatProperty.Value -eq (
                'innervision-static-variation-catalog/v1'
            ) -and
            $null -ne $materializedProperty -and
            $materializedProperty.Value -eq $true
        ) {
            [void]$candidatePaths.Add($manifest.Directory.FullName)
        }
    }
    if ($candidatePaths.Count -ne 1) {
        throw 'Catalog archive must contain exactly one materialized catalog root.'
    }
    return @($candidatePaths)[0]
}

function Move-NormalizedDirectory {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Source,
        [Parameter(Mandatory = $true)]
        [string]$Destination
    )

    if (Test-Path -LiteralPath $Destination) {
        throw 'Normalized deployment directory already exists.'
    }
    Move-Item -LiteralPath $Source -Destination $Destination
    if (-not (Test-Path -LiteralPath $Destination -PathType Container)) {
        throw 'Normalized deployment directory was not created.'
    }
}

function Remove-SafeTree {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$InstallRoot
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    if (
        -not (Test-ContainedPath -Path $Path -Parent $InstallRoot) -or
        [System.IO.Path]::GetFullPath($Path).Equals(
            [System.IO.Path]::GetFullPath($InstallRoot),
            [System.StringComparison]::OrdinalIgnoreCase
        )
    ) {
        throw 'Refusing to remove a path outside the install root.'
    }
    $item = Get-Item -LiteralPath $Path -Force
    Assert-NotReparsePoint -Item $item -Description 'Deployment cleanup path'
    Remove-Item -LiteralPath $Path -Recurse -Force
}

function Invoke-NativeQuiet {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,
        [Parameter(Mandatory = $true)]
        [string]$Description
    )

    & $FilePath @Arguments 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed."
    }
}

function Assert-Python312 {
    param([Parameter(Mandatory = $true)][string]$FilePath)

    $version = @(
        & $FilePath `
            '-I' `
            '-c' `
            'import sys; print(sys.version_info[0], sys.version_info[1], sep=chr(46))' `
            2>$null
    )
    if ($LASTEXITCODE -ne 0 -or ($version -join '').Trim() -ne '3.12') {
        throw 'Python executable must be a working Python 3.12 interpreter.'
    }
}

function Invoke-CatalogValidation {
    param(
        [Parameter(Mandatory = $true)]
        [string]$VenvPython,
        [Parameter(Mandatory = $true)]
        [string]$CatalogRoot,
        [Parameter(Mandatory = $true)]
        [string]$EnvironmentName
    )

    $validationCode = @'
from pathlib import Path
import sys
from analyzer.worker import load_catalog_entries

entries = load_catalog_entries(
    Path(sys.argv[1]),
    target_environment=sys.argv[2],
)
print(len(entries))
'@
    $result = @(
        & $VenvPython `
            '-I' `
            '-c' `
            $validationCode `
            $CatalogRoot `
            $EnvironmentName `
            2>$null
    )
    $exitCode = $LASTEXITCODE
    $countText = ($result -join '').Trim()
    if ($exitCode -ne 0 -or $countText -cnotmatch '^[1-9][0-9]*$') {
        throw 'Catalog validation through analyzer.worker.load_catalog_entries failed.'
    }
    return [int]$countText
}

function Grant-DirectoryAccess {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [System.Security.Principal.SecurityIdentifier]$Sid,
        [Parameter(Mandatory = $true)]
        [System.Security.AccessControl.FileSystemRights]$Rights
    )

    $acl = Get-Acl -LiteralPath $Path
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
        $Sid,
        $Rights,
        (
            [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor
            [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
        ),
        [System.Security.AccessControl.PropagationFlags]::None,
        [System.Security.AccessControl.AccessControlType]::Allow
    )
    [void]$acl.AddAccessRule($rule)
    Set-Acl -LiteralPath $Path -AclObject $acl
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

function Get-RootTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [switch]$Required
    )

    $task = Get-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name `
        -ErrorAction SilentlyContinue
    if ($Required -and $null -eq $task) {
        throw 'Required rollback scheduled task does not exist.'
    }
    return $task
}

function Stop-AndDisableTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [switch]$Required
    )

    $task = Get-RootTask -Name $Name -Required:$Required
    if ($null -eq $task) {
        return
    }
    Disable-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name |
            Out-Null
    $task = Get-RootTask -Name $Name -Required
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskPath $oldTaskPath -TaskName $Name
        $deadline = [DateTime]::UtcNow.AddSeconds(20)
        do {
            Start-Sleep -Milliseconds 250
            $task = Get-RootTask -Name $Name -Required
        } while (
            $task.State -eq 'Running' -and
            [DateTime]::UtcNow -lt $deadline
        )
        if ($task.State -eq 'Running') {
            throw 'Scheduled task did not stop in time.'
        }
    }
}

function Enable-OldTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    [void](Get-RootTask -Name $Name -Required)
    Enable-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name |
            Out-Null
}

function Start-OldTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    [void](Get-RootTask -Name $Name -Required)
    Start-ScheduledTask -TaskPath $oldTaskPath -TaskName $Name
}

function Stop-LegacySynthProcesses {
    $stopped = 0
    $legacyProcesses = @(
        Get-CimInstance Win32_Process -Filter "Name = 'electron.exe'" `
            -ErrorAction SilentlyContinue |
            Where-Object {
                $_.CommandLine -and
                $_.CommandLine.IndexOf(
                    '--synth-rotator',
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0
            }
    )
    foreach ($legacyProcess in $legacyProcesses) {
        & taskkill.exe `
            '/PID' `
            ([string]$legacyProcess.ProcessId) `
            '/T' `
            '/F' `
            1>$null `
            2>$null
        if ($LASTEXITCODE -notin @(0, 128)) {
            throw 'A legacy synth process tree could not be stopped.'
        }
        $stopped += 1
    }
    return $stopped
}

function Stop-CanonicalWorkerProcesses {
    param([Parameter(Mandatory = $true)][string]$InstallRoot)

    $rootText = [System.IO.Path]::GetFullPath($InstallRoot)
    $stopped = 0
    $workerProcesses = @(
        Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" `
            -ErrorAction SilentlyContinue |
            Where-Object {
                $_.ExecutablePath -and
                $_.ExecutablePath.StartsWith(
                    $rootText + '\',
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -and
                $_.CommandLine -and
                $_.CommandLine.IndexOf(
                    'analyzer.cli',
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0 -and
                $_.CommandLine.IndexOf(
                    'worker',
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0 -and
                $_.CommandLine.IndexOf(
                    'run',
                    [System.StringComparison]::OrdinalIgnoreCase
                ) -ge 0
            }
    )
    foreach ($workerProcess in $workerProcesses) {
        & taskkill.exe `
            '/PID' `
            ([string]$workerProcess.ProcessId) `
            '/T' `
            '/F' `
            1>$null `
            2>$null
        if ($LASTEXITCODE -notin @(0, 128)) {
            throw 'A canonical worker process tree could not be stopped.'
        }
        $stopped += 1
    }
    return $stopped
}

function Register-DisplayRecoveryTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$UserName,
        [Parameter(Mandatory = $true)]
        [string]$DisplaySwitchExecutable
    )

    $action = New-ScheduledTaskAction `
        -Execute $DisplaySwitchExecutable `
        -Argument '/external' `
        -WorkingDirectory (Split-Path -Parent $DisplaySwitchExecutable)
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserName
    $principal = New-ScheduledTaskPrincipal `
        -UserId $UserName `
        -LogonType Interactive `
        -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew
    $task = New-ScheduledTask `
        -Action $action `
        -Trigger $trigger `
        -Principal $principal `
        -Settings $settings `
        -Description (
            'Restores the target user console to the external display at logon.'
        )
    Register-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name `
        -InputObject $task `
        -Force |
            Out-Null
}

function Register-FullscreenTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$UserName,
        [Parameter(Mandatory = $true)]
        [string]$PowerShellExecutable,
        [Parameter(Mandatory = $true)]
        [string]$FullscreenScript,
        [Parameter(Mandatory = $true)]
        [string]$ElectronPath,
        [Parameter(Mandatory = $true)]
        [string]$OutputRoot,
        [Parameter(Mandatory = $true)]
        [int]$CropBottomPixels
    )

    $actionTokens = @(
        '-NoLogo',
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-WindowStyle', 'Hidden',
        '-File', $FullscreenScript,
        '-ElectronExecutable', $ElectronPath,
        '-VisibleWidth', '1920',
        '-VisibleHeight', '1080',
        '-CropBottomPixels', ([string]$CropBottomPixels),
        '-LogPath', (Join-Path $OutputRoot 'fullscreen-watchdog.log')
    )
    $actionArgumentLine = (
        $actionTokens |
            ForEach-Object { ConvertTo-TaskActionArgument -Value ([string]$_) }
    ) -join ' '
    $action = New-ScheduledTaskAction `
        -Execute $PowerShellExecutable `
        -Argument $actionArgumentLine `
        -WorkingDirectory (Split-Path -Parent $FullscreenScript)
    $logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $UserName
    $logonTrigger.Delay = 'PT10S'
    $recoveryTrigger = New-ScheduledTaskTrigger `
        -Once `
        -At ((Get-Date).AddMinutes(1)) `
        -RepetitionInterval (New-TimeSpan -Minutes 1) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
    $principal = New-ScheduledTaskPrincipal `
        -UserId $UserName `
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
        -Trigger @($logonTrigger, $recoveryTrigger) `
        -Principal $principal `
        -Settings $settings `
        -Description (
            'Keeps canonical Synth Electron windows borderless and hides ' +
            'operator-only playback controls.'
        )
    Register-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name `
        -InputObject $task `
        -Force |
            Out-Null
}

function Register-WorkerTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$UserName,
        [Parameter(Mandatory = $true)]
        [string]$PowerShellExecutable,
        [Parameter(Mandatory = $true)]
        [string]$LauncherPath,
        [Parameter(Mandatory = $true)]
        [string]$CatalogRoot,
        [Parameter(Mandatory = $true)]
        [string]$OutputRoot,
        [Parameter(Mandatory = $true)]
        [string]$ElectronPath,
        [Parameter(Mandatory = $true)]
        [string]$DesktopPath,
        [Parameter(Mandatory = $true)]
        [string]$EnvironmentName,
        [Parameter(Mandatory = $true)]
        [string]$VenvPython,
        [Parameter(Mandatory = $true)]
        [string]$AnalyzerSourceRoot
    )

    $actionTokens = @(
        '-NoLogo',
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File', $LauncherPath,
        '-CatalogRoot', $CatalogRoot,
        '-OutputRoot', $OutputRoot,
        '-ManifestPath', (Join-Path $CatalogRoot 'manifest.json'),
        '-StopMarker', (Join-Path $OutputRoot 'STOP'),
        '-ElectronExecutable', $ElectronPath,
        '-DesktopExecutable', $DesktopPath,
        '-TargetEnvironment', $EnvironmentName,
        '-PlaybackMode', 'deterministic',
        '-RandomSeed', '1',
        '-RecentHistoryCount', '12',
        '-PythonExecutable', $VenvPython,
        '-AnalyzerSourceRoot', $AnalyzerSourceRoot
    )
    $actionArgumentLine = (
        $actionTokens |
            ForEach-Object { ConvertTo-TaskActionArgument -Value ([string]$_) }
    ) -join ' '
    $action = New-ScheduledTaskAction `
        -Execute $PowerShellExecutable `
        -Argument $actionArgumentLine `
        -WorkingDirectory (Split-Path -Parent $LauncherPath)
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserName
    $trigger.Delay = 'PT30S'
    $principal = New-ScheduledTaskPrincipal `
        -UserId $UserName `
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
        -Description 'Runs the canonical Phase 0 Python worker interactively at logon.'
    Register-ScheduledTask `
        -TaskPath $oldTaskPath `
        -TaskName $Name `
        -InputObject $task `
        -Force |
            Out-Null
}

function Start-AndVerifyDisplayRecoveryTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    [void](Get-RootTask -Name $Name -Required)
    $startedAfter = [DateTime]::Now.AddSeconds(-2)
    Start-ScheduledTask -TaskPath $oldTaskPath -TaskName $Name
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 250
        $task = Get-RootTask -Name $Name -Required
        $info = Get-ScheduledTaskInfo `
            -TaskPath $oldTaskPath `
            -TaskName $Name
        if (
            [DateTime]$info.LastRunTime -ge $startedAfter -and
            $task.State -ne 'Running'
        ) {
            if ([int64]$info.LastTaskResult -ne 0) {
                throw 'Display recovery task returned a nonzero result.'
            }
            return
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Display recovery task did not complete in time.'
}

function Start-AndVerifyWorkerTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    Start-ScheduledTask -TaskPath $oldTaskPath -TaskName $Name
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $runningSince = $null
    do {
        Start-Sleep -Milliseconds 500
        $task = Get-RootTask -Name $Name -Required
        if ($task.State -eq 'Running') {
            if ($null -eq $runningSince) {
                $runningSince = [DateTime]::UtcNow
            } elseif (
                ([DateTime]::UtcNow - $runningSince).TotalSeconds -ge 5
            ) {
                return
            }
        } else {
            $runningSince = $null
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Interactive worker task did not remain running after startup.'
}

function Start-AndVerifyFullscreenTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    Start-ScheduledTask -TaskPath $oldTaskPath -TaskName $Name
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $runningSince = $null
    do {
        Start-Sleep -Milliseconds 500
        $task = Get-RootTask -Name $Name -Required
        if ($task.State -eq 'Running') {
            if ($null -eq $runningSince) {
                $runningSince = [DateTime]::UtcNow
            } elseif (
                ([DateTime]::UtcNow - $runningSince).TotalSeconds -ge 5
            ) {
                return
            }
        } else {
            $runningSince = $null
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Interactive fullscreen task did not remain running after startup.'
}

function Write-SetupRecord {
    param(
        [Parameter(Mandatory = $true)]
        [string]$InstallRoot,
        [Parameter(Mandatory = $true)]
        [System.Collections.IDictionary]$Record
    )

    $setupPath = Join-Path $InstallRoot 'setup.json'
    $temporaryPath = Join-Path $InstallRoot (
        'setup.json.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    )
    $backupPath = Join-Path $InstallRoot (
        'setup.json.' + [Guid]::NewGuid().ToString('N') + '.backup'
    )
    $json = $Record | ConvertTo-Json -Depth 6
    $utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
    try {
        [System.IO.File]::WriteAllText(
            $temporaryPath,
            $json + "`n",
            $utf8WithoutBom
        )
        if (Test-Path -LiteralPath $setupPath) {
            $setupItem = Get-Item -LiteralPath $setupPath -Force
            if ($setupItem.PSIsContainer) {
                throw 'Setup record path cannot be a directory.'
            }
            Assert-NotReparsePoint `
                -Item $setupItem `
                -Description 'Setup record'
            [System.IO.File]::Replace($temporaryPath, $setupPath, $backupPath)
            Remove-Item -LiteralPath $backupPath -Force
        } else {
            [System.IO.File]::Move($temporaryPath, $setupPath)
        }
    } finally {
        if (Test-Path -LiteralPath $temporaryPath -PathType Leaf) {
            Remove-Item `
                -LiteralPath $temporaryPath `
                -Force `
                -ErrorAction SilentlyContinue
        }
        if (Test-Path -LiteralPath $backupPath -PathType Leaf) {
            Remove-Item `
                -LiteralPath $backupPath `
                -Force `
                -ErrorAction SilentlyContinue
        }
    }
    return ($Record | ConvertTo-Json -Depth 6 -Compress)
}

$mutex = $null
$mutexAcquired = $false
$installRoot = ''
$stagePath = ''
$currentPath = ''
$backupCurrentPath = ''
$failedCurrentPath = ''
$deploymentId = (
    [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '-' +
    [Guid]::NewGuid().ToString('N')
)
$phase = 'initialization'
$sourceHash = ''
$catalogHash = ''
$catalogEntryCount = 0
$resolvedPython = ''
$resolvedElectron = ''
$resolvedDesktop = ''
$resolvedDisplaySwitch = ''
$targetAccount = $null
$cutoverStarted = $false
$currentBackedUp = $false
$promoted = $false
$legacyProcessTreesStopped = 0
$canonicalWorkerTreesStopped = 0

try {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw 'Windows is required.'
    }
    Assert-Administrator
    if (
        $TaskName -cne $TaskName.Trim() -or
        $DisplayRecoveryTaskName -cne $DisplayRecoveryTaskName.Trim() -or
        $FullscreenTaskName -cne $FullscreenTaskName.Trim() -or
        $OldTaskName -cne $OldTaskName.Trim() -or
        $TargetUser -cne $TargetUser.Trim()
    ) {
        throw 'Task and target user names cannot have surrounding whitespace.'
    }
    $taskNames = @(
        $TaskName,
        $DisplayRecoveryTaskName,
        $FullscreenTaskName,
        $OldTaskName
    )
    for ($left = 0; $left -lt $taskNames.Count; $left += 1) {
        for ($right = $left + 1; $right -lt $taskNames.Count; $right += 1) {
            if ($taskNames[$left].Equals(
                $taskNames[$right],
                [System.StringComparison]::OrdinalIgnoreCase
            )) {
                throw (
                    'Worker, display recovery, fullscreen, and legacy task ' +
                    'names must differ.'
                )
            }
        }
    }

    $mutex = New-Object System.Threading.Mutex(
        $false,
        'Global\InnervisionPhase0WorkerBootstrap'
    )
    try {
        $mutexAcquired = $mutex.WaitOne([TimeSpan]::FromSeconds(30))
    } catch [System.Threading.AbandonedMutexException] {
        $mutexAcquired = $true
    }
    if (-not $mutexAcquired) {
        throw 'Another worker bootstrap or rollback is already running.'
    }

    $phase = 'input verification'
    $resolvedSourceArchive = Resolve-RequiredFile `
        -Path $SourceArchivePath `
        -Description 'Source archive' `
        -RequiredExtension '.zip'
    $resolvedCatalogArchive = Resolve-RequiredFile `
        -Path $CatalogArchivePath `
        -Description 'Catalog archive' `
        -RequiredExtension '.zip'

    # Both archives are authenticated before any archive content is extracted.
    $sourceHash = Assert-ArchiveHash `
        -Path $resolvedSourceArchive `
        -ExpectedSha256 $SourceArchiveSha256 `
        -Description 'Source archive'
    $catalogHash = Assert-ArchiveHash `
        -Path $resolvedCatalogArchive `
        -ExpectedSha256 $CatalogArchiveSha256 `
        -Description 'Catalog archive'

    $resolvedPython = Resolve-RequiredFile `
        -Path $PythonExecutable `
        -Description 'Python executable' `
        -RequiredExtension '.exe'
    Assert-Python312 -FilePath $resolvedPython
    $resolvedElectron = Resolve-RequiredFile `
        -Path $ElectronExecutable `
        -Description 'Electron executable' `
        -RequiredExtension '.exe'
    $resolvedDesktop = Resolve-RequiredFile `
        -Path $DesktopExecutable `
        -Description 'Desktop executable' `
        -RequiredExtension '.exe'
    $resolvedDisplaySwitch = Resolve-RequiredFile `
        -Path (Join-Path $env:SystemRoot 'System32\DisplaySwitch.exe') `
        -Description 'DisplaySwitch executable' `
        -RequiredExtension '.exe'
    $targetAccount = Resolve-LocalTargetUser -UserName $TargetUser

    $installRoot = Initialize-InstallRoot -Path $Root
    $stagingRoot = Join-Path $installRoot '.staging'
    $rollbackRoot = Join-Path $installRoot '.rollback'
    $failedRoot = Join-Path $installRoot '.failed'
    $outputRoot = Join-Path $installRoot 'output'
    foreach ($directory in @(
        $stagingRoot,
        $rollbackRoot,
        $failedRoot,
        $outputRoot
    )) {
        if (Test-Path -LiteralPath $directory) {
            $item = Get-Item -LiteralPath $directory -Force
            Assert-NotReparsePoint `
                -Item $item `
                -Description 'Deployment directory'
            if (-not $item.PSIsContainer) {
                throw 'Deployment path exists but is not a directory.'
            }
        } else {
            New-Item -ItemType Directory -Path $directory | Out-Null
        }
    }
    $stagePath = Join-Path $stagingRoot $deploymentId
    $currentPath = Join-Path $installRoot 'current'
    $backupCurrentPath = Join-Path (
        Join-Path $rollbackRoot $deploymentId
    ) 'current'
    $failedCurrentPath = Join-Path (
        Join-Path $failedRoot $deploymentId
    ) 'current'
    if (Test-Path -LiteralPath $stagePath) {
        throw 'Unique staging directory already exists.'
    }
    New-Item -ItemType Directory -Path $stagePath | Out-Null

    $phase = 'archive extraction'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $sourceUnpacked = Join-Path $stagePath 'source-unpacked'
    $catalogUnpacked = Join-Path $stagePath 'catalog-unpacked'
    Expand-SafeZip `
        -ArchivePath $resolvedSourceArchive `
        -Destination $sourceUnpacked `
        -Description 'Source archive'
    Expand-SafeZip `
        -ArchivePath $resolvedCatalogArchive `
        -Destination $catalogUnpacked `
        -Description 'Catalog archive'

    $sourceRepositoryRoot = Get-SourceRepositoryRoot `
        -ExtractedRoot $sourceUnpacked
    $catalogArchiveRoot = Get-CatalogArchiveRoot `
        -ExtractedRoot $catalogUnpacked
    $stageSource = Join-Path $stagePath 'source'
    $stageCatalog = Join-Path $stagePath 'catalog'
    Move-NormalizedDirectory `
        -Source $sourceRepositoryRoot `
        -Destination $stageSource
    Move-NormalizedDirectory `
        -Source $catalogArchiveRoot `
        -Destination $stageCatalog
    Remove-SafeTree -Path $sourceUnpacked -InstallRoot $installRoot
    Remove-SafeTree -Path $catalogUnpacked -InstallRoot $installRoot

    $phase = 'runtime staging'
    $stageScripts = Join-Path $stagePath 'scripts'
    New-Item -ItemType Directory -Path $stageScripts | Out-Null
    foreach ($scriptName in $runtimeScriptNames) {
        $scriptSource = Resolve-RequiredFile `
            -Path (Join-Path (Join-Path $stageSource 'scripts') $scriptName) `
            -Description 'Committed worker script' `
            -RequiredExtension '.ps1'
        Copy-Item `
            -LiteralPath $scriptSource `
            -Destination (Join-Path $stageScripts $scriptName)
    }

    $stageVenv = Join-Path $stagePath 'venv'
    Invoke-NativeQuiet `
        -FilePath $resolvedPython `
        -Arguments @('-I', '-m', 'venv', '--copies', $stageVenv) `
        -Description 'Virtual environment creation'
    $stageVenvPython = Resolve-RequiredFile `
        -Path (Join-Path $stageVenv 'Scripts\python.exe') `
        -Description 'Staged virtual environment Python' `
        -RequiredExtension '.exe'
    $analyzerProject = Join-Path $stageSource 'analyzer'
    $pipArguments = @(
        '-I',
        '-m', 'pip',
        'install',
        '--isolated',
        '--disable-pip-version-check',
        '--no-input',
        '--no-color',
        '--no-cache-dir',
        '--index-url', 'https://pypi.org/simple',
        $analyzerProject
    ) + $runtimePackages
    Invoke-NativeQuiet `
        -FilePath $stageVenvPython `
        -Arguments $pipArguments `
        -Description 'Analyzer runtime installation'
    Invoke-NativeQuiet `
        -FilePath $stageVenvPython `
        -Arguments @(
            '-I',
            '-c',
            'from analyzer.cli import main; assert callable(main)'
        ) `
        -Description 'Analyzer import validation'

    $phase = 'catalog validation'
    $catalogEntryCount = Invoke-CatalogValidation `
        -VenvPython $stageVenvPython `
        -CatalogRoot $stageCatalog `
        -EnvironmentName $TargetEnvironment
    if (Test-Path -LiteralPath (Join-Path $outputRoot 'STOP')) {
        throw 'The new worker STOP marker must be cleared before deployment.'
    }
    Grant-DirectoryAccess `
        -Path $outputRoot `
        -Sid $targetAccount.Sid `
        -Rights ([System.Security.AccessControl.FileSystemRights]::Modify)

    [void](Get-RootTask -Name $OldTaskName -Required)
    $powerShellPath = Resolve-RequiredFile `
        -Path (
            Join-Path $env:SystemRoot (
                'System32\WindowsPowerShell\v1.0\powershell.exe'
            )
        ) `
        -Description 'Windows PowerShell executable' `
        -RequiredExtension '.exe'

    $phase = 'atomic promotion'
    $cutoverStarted = $true
    Stop-AndDisableTask -Name $FullscreenTaskName
    Stop-AndDisableTask -Name $TaskName
    $canonicalWorkerTreesStopped = Stop-CanonicalWorkerProcesses `
        -InstallRoot $installRoot
    Stop-AndDisableTask -Name $OldTaskName -Required
    $legacyProcessTreesStopped = Stop-LegacySynthProcesses
    if (Test-Path -LiteralPath $currentPath) {
        $currentItem = Get-Item -LiteralPath $currentPath -Force
        Assert-NotReparsePoint `
            -Item $currentItem `
            -Description 'Current deployment'
        $backupParent = Split-Path -Parent $backupCurrentPath
        New-Item -ItemType Directory -Path $backupParent | Out-Null
        Move-Item `
            -LiteralPath $currentPath `
            -Destination $backupCurrentPath
        $currentBackedUp = $true
    }
    # One same-volume rename promotes source, catalog, venv, and scripts together.
    Move-Item -LiteralPath $stagePath -Destination $currentPath
    $promoted = $true
    Grant-DirectoryAccess `
        -Path $currentPath `
        -Sid $targetAccount.Sid `
        -Rights ([System.Security.AccessControl.FileSystemRights]::ReadAndExecute)

    $phase = 'post-promotion validation'
    $currentVenvPython = Resolve-RequiredFile `
        -Path (Join-Path $currentPath 'venv\Scripts\python.exe') `
        -Description 'Promoted virtual environment Python' `
        -RequiredExtension '.exe'
    Invoke-NativeQuiet `
        -FilePath $currentVenvPython `
        -Arguments @(
            '-I',
            '-c',
            'from analyzer.cli import main; assert callable(main)'
        ) `
        -Description 'Promoted analyzer import validation'
    $promotedCatalogCount = Invoke-CatalogValidation `
        -VenvPython $currentVenvPython `
        -CatalogRoot (Join-Path $currentPath 'catalog') `
        -EnvironmentName $TargetEnvironment
    if ($promotedCatalogCount -ne $catalogEntryCount) {
        throw 'Promoted catalog entry count changed unexpectedly.'
    }

    $phase = 'display recovery task registration'
    Register-DisplayRecoveryTask `
        -Name $DisplayRecoveryTaskName `
        -UserName $targetAccount.Name `
        -DisplaySwitchExecutable $resolvedDisplaySwitch
    Start-AndVerifyDisplayRecoveryTask -Name $DisplayRecoveryTaskName

    $phase = 'fullscreen task registration'
    $currentFullscreenScript = Join-Path (
        $currentPath
    ) 'scripts\windows-synth-fullscreen.ps1'
    Register-FullscreenTask `
        -Name $FullscreenTaskName `
        -UserName $targetAccount.Name `
        -PowerShellExecutable $powerShellPath `
        -FullscreenScript $currentFullscreenScript `
        -ElectronPath $resolvedElectron `
        -OutputRoot $outputRoot `
        -CropBottomPixels $FullscreenCropBottomPixels
    Start-AndVerifyFullscreenTask -Name $FullscreenTaskName

    $phase = 'worker task registration'
    $currentLauncher = Join-Path $currentPath 'scripts\windows-worker-run.ps1'
    Register-WorkerTask `
        -Name $TaskName `
        -UserName $targetAccount.Name `
        -PowerShellExecutable $powerShellPath `
        -LauncherPath $currentLauncher `
        -CatalogRoot (Join-Path $currentPath 'catalog') `
        -OutputRoot $outputRoot `
        -ElectronPath $resolvedElectron `
        -DesktopPath $resolvedDesktop `
        -EnvironmentName $TargetEnvironment `
        -VenvPython $currentVenvPython `
        -AnalyzerSourceRoot (Join-Path $currentPath 'source\analyzer')
    Start-Sleep -Seconds $workerTriggerDelaySeconds
    Start-AndVerifyWorkerTask -Name $TaskName

    $phase = 'setup record'
    $record = [ordered]@{
        schema = $setupSchema
        status = 'installed'
        completed_at_utc = [DateTime]::UtcNow.ToString('o')
        deployment_id = $deploymentId
        install_root = $installRoot
        active_root = $currentPath
        source_root = (Join-Path $currentPath 'source')
        catalog_root = (Join-Path $currentPath 'catalog')
        scripts_root = (Join-Path $currentPath 'scripts')
        venv_python = $currentVenvPython
        output_root = $outputRoot
        source_archive_sha256 = $sourceHash
        catalog_archive_sha256 = $catalogHash
        catalog_entries = $catalogEntryCount
        runtime_packages = $runtimePackages
        base_python = $resolvedPython
        electron_executable = $resolvedElectron
        desktop_executable = $resolvedDesktop
        target_user = $targetAccount.Name
        target_user_sid = $targetAccount.SidValue
        task_name = $TaskName
        display_recovery_task_name = $DisplayRecoveryTaskName
        fullscreen_task_name = $FullscreenTaskName
        fullscreen_crop_bottom_pixels = $FullscreenCropBottomPixels
        worker_trigger_delay_seconds = $workerTriggerDelaySeconds
        old_task_name = $OldTaskName
        target_environment = $TargetEnvironment
        playback_mode = 'deterministic'
        old_task_retained = $true
        old_task_enabled = $false
        legacy_process_trees_stopped = $legacyProcessTreesStopped
        canonical_worker_trees_stopped = $canonicalWorkerTreesStopped
        previous_bundle = if ($currentBackedUp) {
            $backupCurrentPath
        } else {
            $null
        }
        rollback_script = (
            Join-Path $currentPath 'scripts\windows-worker-rollback.ps1'
        )
    }
    $setupOutput = Write-SetupRecord `
        -InstallRoot $installRoot `
        -Record $record
    Write-Output $setupOutput
} catch {
    $failureReason = ConvertTo-SafeFailureReason -Message $_.Exception.Message
    $failedPhase = $phase
    $rollbackComplete = $true
    $newTaskQuiesced = $true
    $oldTaskReenabled = $false

    if ($cutoverStarted) {
        try {
            Stop-AndDisableTask -Name $FullscreenTaskName
        } catch {
            $rollbackComplete = $false
        }
        try {
            Stop-AndDisableTask -Name $TaskName
        } catch {
            $rollbackComplete = $false
            $newTaskQuiesced = $false
        }
        try {
            Enable-OldTask -Name $OldTaskName
            $oldTaskReenabled = $true
        } catch {
            $rollbackComplete = $false
        }
        if (
            $newTaskQuiesced -and
            $promoted -and
            (Test-Path -LiteralPath $currentPath)
        ) {
            try {
                $failedParent = Split-Path -Parent $failedCurrentPath
                if (-not (Test-Path -LiteralPath $failedParent)) {
                    New-Item -ItemType Directory -Path $failedParent | Out-Null
                }
                Move-Item `
                    -LiteralPath $currentPath `
                    -Destination $failedCurrentPath
                $promoted = $false
            } catch {
                $rollbackComplete = $false
            }
        }
        if (
            $newTaskQuiesced -and
            $currentBackedUp -and
            (Test-Path -LiteralPath $backupCurrentPath) -and
            -not (Test-Path -LiteralPath $currentPath)
        ) {
            try {
                Move-Item `
                    -LiteralPath $backupCurrentPath `
                    -Destination $currentPath
                $currentBackedUp = $false
            } catch {
                $rollbackComplete = $false
            }
        }
        if ($newTaskQuiesced -and $oldTaskReenabled) {
            try {
                Start-OldTask -Name $OldTaskName
            } catch {
                $rollbackComplete = $false
            }
        }
    }

    if (
        -not [string]::IsNullOrWhiteSpace($stagePath) -and
        -not [string]::IsNullOrWhiteSpace($installRoot) -and
        (Test-Path -LiteralPath $stagePath)
    ) {
        try {
            Remove-SafeTree -Path $stagePath -InstallRoot $installRoot
        } catch {
            $rollbackComplete = $false
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($installRoot)) {
        try {
            $failureRecord = [ordered]@{
                schema = $setupSchema
                status = if ($cutoverStarted -and $rollbackComplete) {
                    'rolled_back'
                } else {
                    'failed'
                }
                completed_at_utc = [DateTime]::UtcNow.ToString('o')
                deployment_id = $deploymentId
                failure_phase = $failedPhase
                failure_reason = $failureReason
                install_root = $installRoot
                source_archive_sha256 = $sourceHash
                catalog_archive_sha256 = $catalogHash
                task_name = $TaskName
                display_recovery_task_name = $DisplayRecoveryTaskName
                fullscreen_task_name = $FullscreenTaskName
                fullscreen_crop_bottom_pixels = $FullscreenCropBottomPixels
                worker_trigger_delay_seconds = $workerTriggerDelaySeconds
                old_task_name = $OldTaskName
                target_environment = $TargetEnvironment
                playback_mode = 'deterministic'
                cutover_started = $cutoverStarted
                rollback_complete = $rollbackComplete
                new_task_quiesced = $newTaskQuiesced
                old_task_reenabled = $oldTaskReenabled
            }
            $failureOutput = Write-SetupRecord `
                -InstallRoot $installRoot `
                -Record $failureRecord
            Write-Output $failureOutput
        } catch {
            $rollbackComplete = $false
        }
    }

    if ($rollbackComplete) {
        throw (
            "Windows worker bootstrap failed during '$failedPhase': " +
            "$failureReason; rollback completed."
        )
    }
    throw (
        "Windows worker bootstrap failed during '$failedPhase': " +
        "$failureReason; rollback may be incomplete."
    )
} finally {
    if ($mutexAcquired -and $null -ne $mutex) {
        $mutex.ReleaseMutex()
    }
    if ($null -ne $mutex) {
        $mutex.Dispose()
    }
}
