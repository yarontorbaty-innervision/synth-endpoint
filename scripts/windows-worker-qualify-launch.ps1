[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet(
        'Snapshot',
        'WorkerCrash',
        'SynthCrash',
        'DesktopCrash',
        'RdpDisconnect',
        'NetworkOutage',
        'DiskPressure',
        'AuthExpiry'
    )]
    [string]$Mode,

    [ValidateRange(1, 60)]
    [int]$NetworkOutageSeconds = 30
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

$installRoot = 'C:\qa\phase0-v3'
$setupSchema = 'innervision-phase0-windows-setup/v1'
$qualificationSchema = 'innervision-phase0-windows-qualification/v1'
$temporaryTaskPrefix = 'Innervision Phase0 Qualification '
$launcherMutexName = 'Global\InnervisionPhase0QualificationLaunch'
$maximumSetupBytes = 1MB
$maximumQualificationRecordBytes = 4MB
$modeTimeoutSeconds = @{
    Snapshot = 120
    WorkerCrash = 240
    SynthCrash = 240
    DesktopCrash = 240
    RdpDisconnect = 240
    NetworkOutage = 300
    DiskPressure = 120
    AuthExpiry = 120
}
$allowedSetupProperties = @(
    'schema',
    'status',
    'completed_at_utc',
    'deployment_id',
    'install_root',
    'active_root',
    'source_root',
    'catalog_root',
    'scripts_root',
    'venv_python',
    'output_root',
    'source_archive_sha256',
    'catalog_archive_sha256',
    'catalog_entries',
    'runtime_packages',
    'base_python',
    'electron_executable',
    'desktop_executable',
    'target_user',
    'target_user_sid',
    'task_name',
    'display_recovery_task_name',
    'worker_trigger_delay_seconds',
    'old_task_name',
    'target_environment',
    'playback_mode',
    'old_task_retained',
    'old_task_enabled',
    'legacy_process_trees_stopped',
    'canonical_worker_trees_stopped',
    'previous_bundle',
    'rollback_script'
)
$allowedQualificationProperties = @(
    'schema',
    'timestamp',
    'qualification_id',
    'mode',
    'status',
    'failure_reason',
    'failure_detail',
    'started_at_utc',
    'ended_at_utc',
    'duration_seconds',
    'before',
    'after',
    'deltas',
    'fault'
)
$internalFailureDetails = @(
    'administrator_or_system_required',
    'concurrent_qualification_launch',
    'external_operation_failed',
    'install_root_invalid',
    'network_duration_mode_mismatch',
    'qualification_output_invalid',
    'qualification_record_count_mismatch',
    'qualification_record_invalid',
    'qualification_record_missing',
    'qualification_record_task_result_mismatch',
    'qualification_record_too_large',
    'required_path_invalid',
    'required_path_reparse_point',
    'setup_identity_contract_invalid',
    'setup_path_contract_mismatch',
    'setup_record_invalid',
    'setup_record_not_non_secret',
    'temporary_task_contract_mismatch',
    'temporary_task_missing',
    'temporary_task_stop_timeout',
    'temporary_task_timeout',
    'temporary_task_unregister_failed',
    'windows_required'
)

function Test-OrdinalPathEqual {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Left,
        [Parameter(Mandatory = $true)]
        [string]$Right
    )

    try {
        $leftPath = [System.IO.Path]::GetFullPath($Left).TrimEnd('\')
        $rightPath = [System.IO.Path]::GetFullPath($Right).TrimEnd('\')
    } catch {
        return $false
    }
    return $leftPath.Equals(
        $rightPath,
        [System.StringComparison]::OrdinalIgnoreCase
    )
}

function Test-PathContained {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Parent
    )

    try {
        $fullPath = [System.IO.Path]::GetFullPath($Path)
        $fullParent = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\')
    } catch {
        return $false
    }
    return (
        $fullPath.Equals(
            $fullParent,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        $fullPath.StartsWith(
            $fullParent + '\',
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
}

function Get-RequiredProperty {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Object,
        [Parameter(Mandatory = $true)]
        [string]$Name
    )

    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) {
        throw 'setup_record_invalid'
    }
    return $property.Value
}

function Assert-RequiredPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Leaf', 'Container')]
        [string]$PathType
    )

    if (
        [string]::IsNullOrWhiteSpace($Path) -or
        -not [System.IO.Path]::IsPathRooted($Path) -or
        $Path.StartsWith('\\')
    ) {
        throw 'required_path_invalid'
    }
    try {
        $fullPath = [System.IO.Path]::GetFullPath($Path)
        $pathRoot = [System.IO.Path]::GetPathRoot($fullPath)
    } catch {
        throw 'required_path_invalid'
    }
    if (
        [string]::IsNullOrWhiteSpace($pathRoot) -or
        $fullPath.Substring($pathRoot.Length).Contains(':') -or
        -not (Test-Path -LiteralPath $fullPath -PathType $PathType)
    ) {
        throw 'required_path_invalid'
    }

    $currentPath = $pathRoot
    $relativePath = $fullPath.Substring($pathRoot.Length)
    foreach ($segment in $relativePath.Split(
        [System.IO.Path]::DirectorySeparatorChar
    )) {
        if ([string]::IsNullOrWhiteSpace($segment)) {
            continue
        }
        $currentPath = Join-Path $currentPath $segment
        $component = Get-Item `
            -LiteralPath $currentPath `
            -Force `
            -ErrorAction SilentlyContinue
        if ($null -eq $component) {
            throw 'required_path_invalid'
        }
        if (
            ($component.Attributes -band (
                [System.IO.FileAttributes]::ReparsePoint
            )) -ne 0
        ) {
            throw 'required_path_reparse_point'
        }
    }
    return (Get-Item -LiteralPath $fullPath -Force).FullName
}

function Assert-AdministratorOrSystem {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
    $isLocalSystem = (
        $null -ne $identity.User -and
        $identity.User.Value -ceq 'S-1-5-18'
    )
    if (
        -not $isLocalSystem -and
        -not $principal.IsInRole(
            [System.Security.Principal.WindowsBuiltInRole]::Administrator
        )
    ) {
        throw 'administrator_or_system_required'
    }
}

function Get-TranslatedSidValue {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Identity
    )

    if ([string]::IsNullOrWhiteSpace($Identity)) {
        return $null
    }
    if ($Identity -cmatch '^S-[0-9]+(?:-[0-9]+)+$') {
        try {
            $sid = New-Object System.Security.Principal.SecurityIdentifier(
                $Identity
            )
            return $sid.Value
        } catch {
            return $null
        }
    }
    try {
        $account = New-Object System.Security.Principal.NTAccount(
            $Identity
        )
        $sid = $account.Translate(
            [System.Security.Principal.SecurityIdentifier]
        )
        return $sid.Value
    } catch {
        return $null
    }
}

function Test-IdentitySidEqual {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Identity,
        [Parameter(Mandatory = $true)]
        [string]$ExpectedSid
    )

    $actualSid = Get-TranslatedSidValue -Identity $Identity
    return (
        $null -ne $actualSid -and
        $actualSid.Equals(
            $ExpectedSid,
            [System.StringComparison]::OrdinalIgnoreCase
        )
    )
}

function Assert-NoSecretPropertyNames {
    param(
        [AllowNull()]
        [object]$Value,
        [int]$Depth = 0
    )

    if ($null -eq $Value) {
        return
    }
    if ($Depth -gt 12) {
        throw 'setup_record_invalid'
    }
    if ($Value -is [string]) {
        if ($Value -match '(?i)^\s*(?:https?|ftp)://') {
            throw 'setup_record_not_non_secret'
        }
        return
    }
    if ($Value -is [System.Collections.IDictionary]) {
        foreach ($key in $Value.Keys) {
            if ([string]$key -match (
                '(?i)(api.?key|authorization|bearer|credential|password|' +
                'secret|token|sas)'
            )) {
                throw 'setup_record_not_non_secret'
            }
            Assert-NoSecretPropertyNames `
                -Value $Value[$key] `
                -Depth ($Depth + 1)
        }
        return
    }
    if ($Value -is [pscustomobject]) {
        foreach ($property in $Value.PSObject.Properties) {
            if ($property.Name -match (
                '(?i)(api.?key|authorization|bearer|credential|password|' +
                'secret|token|sas)'
            )) {
                throw 'setup_record_not_non_secret'
            }
            Assert-NoSecretPropertyNames `
                -Value $property.Value `
                -Depth ($Depth + 1)
        }
        return
    }
    if ($Value -is [System.Collections.IEnumerable]) {
        foreach ($item in $Value) {
            Assert-NoSecretPropertyNames -Value $item -Depth ($Depth + 1)
        }
    }
}

function ConvertTo-SanitizedInternalFailureDetail {
    param(
        [Parameter(Mandatory = $true)]
        [System.Management.Automation.ErrorRecord]$ErrorRecord
    )

    $message = [string]$ErrorRecord.Exception.Message
    if ($internalFailureDetails -ccontains $message) {
        return $message
    }
    return 'external_operation_failed'
}

function Get-ValidatedSetup {
    param([Parameter(Mandatory = $true)][string]$Root)

    if (-not (Test-OrdinalPathEqual -Left $Root -Right $installRoot)) {
        throw 'install_root_invalid'
    }
    [void](Assert-RequiredPath -Path $Root -PathType Container)
    $setupPath = Join-Path $Root 'setup.json'
    $setupFile = Assert-RequiredPath -Path $setupPath -PathType Leaf
    if ((Get-Item -LiteralPath $setupFile).Length -gt $maximumSetupBytes) {
        throw 'setup_record_invalid'
    }
    try {
        $setup = Get-Content -LiteralPath $setupFile -Raw -Encoding UTF8 |
            ConvertFrom-Json
    } catch {
        throw 'setup_record_invalid'
    }
    if ($null -eq $setup -or $setup -isnot [pscustomobject]) {
        throw 'setup_record_invalid'
    }
    Assert-NoSecretPropertyNames -Value $setup
    $setupPropertyNames = @($setup.PSObject.Properties.Name)
    if ($setupPropertyNames.Count -ne $allowedSetupProperties.Count) {
        throw 'setup_record_invalid'
    }
    foreach ($name in $allowedSetupProperties) {
        if ($setupPropertyNames -cnotcontains $name) {
            throw 'setup_record_invalid'
        }
    }
    if (
        (Get-RequiredProperty -Object $setup -Name 'schema') -cne $setupSchema -or
        (Get-RequiredProperty -Object $setup -Name 'status') -cne 'installed'
    ) {
        throw 'setup_record_invalid'
    }

    $expectedPaths = [ordered]@{
        install_root = $Root
        active_root = (Join-Path $Root 'current')
        source_root = (Join-Path $Root 'current\source')
        catalog_root = (Join-Path $Root 'current\catalog')
        scripts_root = (Join-Path $Root 'current\scripts')
        venv_python = (Join-Path $Root 'current\venv\Scripts\python.exe')
        output_root = (Join-Path $Root 'output')
    }
    foreach ($name in $expectedPaths.Keys) {
        $actual = [string](Get-RequiredProperty -Object $setup -Name $name)
        if (-not (Test-OrdinalPathEqual -Left $actual -Right $expectedPaths[$name])) {
            throw 'setup_path_contract_mismatch'
        }
        $pathType = if ($name -eq 'venv_python') { 'Leaf' } else { 'Container' }
        [void](Assert-RequiredPath -Path $actual -PathType $pathType)
    }

    $qualifier = Join-Path (
        $expectedPaths.scripts_root
    ) 'windows-worker-qualify.ps1'
    $operatorLauncher = Join-Path (
        $expectedPaths.scripts_root
    ) 'windows-worker-qualify-launch.ps1'
    $qualifier = Assert-RequiredPath -Path $qualifier -PathType Leaf
    [void](Assert-RequiredPath -Path $operatorLauncher -PathType Leaf)
    if (
        -not (Test-PathContained `
            -Path $qualifier `
            -Parent $expectedPaths.scripts_root) -or
        -not (Test-OrdinalPathEqual `
            -Left (Split-Path -Parent $qualifier) `
            -Right $expectedPaths.scripts_root)
    ) {
        throw 'setup_path_contract_mismatch'
    }

    $targetUser = [string](Get-RequiredProperty -Object $setup -Name 'target_user')
    $targetUserSid = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'target_user_sid')
    $translatedSid = Get-TranslatedSidValue -Identity $targetUser
    if (
        $targetUser -cnotmatch (
            '^[A-Za-z0-9._-]{1,64}\\[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$'
        ) -or
        $targetUserSid -cnotmatch (
            '^S-1-5-21-[0-9]+-[0-9]+-[0-9]+-[0-9]+$'
        ) -or
        $null -eq $translatedSid -or
        -not $translatedSid.Equals(
            $targetUserSid,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        (Get-RequiredProperty -Object $setup -Name 'playback_mode') -cne (
            'deterministic'
        )
    ) {
        throw 'setup_identity_contract_invalid'
    }

    $powerShell = Join-Path $env:SystemRoot (
        'System32\WindowsPowerShell\v1.0\powershell.exe'
    )
    $powerShell = Assert-RequiredPath -Path $powerShell -PathType Leaf
    return [pscustomobject]@{
        install_root = $expectedPaths.install_root
        scripts_root = $expectedPaths.scripts_root
        output_root = $expectedPaths.output_root
        qualifier = $qualifier
        powershell = $powerShell
        target_user = $targetUser
        target_user_sid = $targetUserSid
    }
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

function Get-QualificationTaskArguments {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [string]$QualificationMode,
        [Parameter(Mandatory = $true)]
        [int]$OutageSeconds
    )

    $argumentValues = @(
        '-NoLogo',
        '-NoProfile',
        '-NonInteractive',
        '-ExecutionPolicy', 'Bypass',
        '-File', $Setup.qualifier,
        '-Mode', $QualificationMode
    )
    if ($QualificationMode -ceq 'NetworkOutage') {
        $argumentValues += @(
            '-NetworkOutageSeconds',
            ([string]$OutageSeconds)
        )
    }
    return (
        $argumentValues |
            ForEach-Object { ConvertTo-TaskActionArgument -Value ([string]$_) }
    ) -join ' '
}

function Get-QualificationFileCursor {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $path = Join-Path $Setup.output_root 'qualification.jsonl'
    if (-not (Test-PathContained -Path $path -Parent $Setup.output_root)) {
        throw 'qualification_output_invalid'
    }
    if (-not (Test-Path -LiteralPath $path)) {
        return [int64]0
    }
    $path = Assert-RequiredPath -Path $path -PathType Leaf
    $stream = $null
    try {
        $stream = New-Object System.IO.FileStream(
            $path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            (
                [System.IO.FileShare]::ReadWrite -bor
                [System.IO.FileShare]::Delete
            )
        )
        if ($stream.Length -gt 0) {
            [void]$stream.Seek(-1, [System.IO.SeekOrigin]::End)
            if ($stream.ReadByte() -ne 10) {
                throw 'qualification_output_invalid'
            }
        }
        return [int64]$stream.Length
    } finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
    }
}

function Get-AppendedQualificationRecordLine {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [int64]$Offset
    )

    $path = Join-Path $Setup.output_root 'qualification.jsonl'
    if (-not (Test-Path -LiteralPath $path)) {
        if ($Offset -eq 0) {
            return $null
        }
        throw 'qualification_output_invalid'
    }
    $path = Assert-RequiredPath -Path $path -PathType Leaf
    if (-not (Test-PathContained -Path $path -Parent $Setup.output_root)) {
        throw 'qualification_output_invalid'
    }

    $stream = $null
    try {
        $stream = New-Object System.IO.FileStream(
            $path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            (
                [System.IO.FileShare]::ReadWrite -bor
                [System.IO.FileShare]::Delete
            )
        )
        if ($stream.Length -lt $Offset) {
            throw 'qualification_output_invalid'
        }
        $appendedLength = $stream.Length - $Offset
        if ($appendedLength -eq 0) {
            return $null
        }
        if ($appendedLength -gt $maximumQualificationRecordBytes) {
            throw 'qualification_record_too_large'
        }
        [void]$stream.Seek($Offset, [System.IO.SeekOrigin]::Begin)
        $bytes = New-Object byte[] ([int]$appendedLength)
        $read = 0
        while ($read -lt $bytes.Length) {
            $count = $stream.Read($bytes, $read, $bytes.Length - $read)
            if ($count -le 0) {
                break
            }
            $read += $count
        }
        if ($read -ne $bytes.Length) {
            return $null
        }
        if ($bytes[$bytes.Length - 1] -ne 10) {
            return $null
        }
        try {
            $utf8 = New-Object System.Text.UTF8Encoding($false, $true)
            $text = $utf8.GetString($bytes)
        } catch {
            throw 'qualification_record_invalid'
        }
        $withoutNewline = $text.Substring(0, $text.Length - 1)
        if ($withoutNewline.Contains("`n")) {
            throw 'qualification_record_count_mismatch'
        }
        if ($withoutNewline.EndsWith("`r")) {
            $withoutNewline = $withoutNewline.Substring(
                0,
                $withoutNewline.Length - 1
            )
        }
        if (
            [string]::IsNullOrWhiteSpace($withoutNewline) -or
            $withoutNewline.Contains("`r")
        ) {
            throw 'qualification_record_invalid'
        }
        return $withoutNewline
    } finally {
        if ($null -ne $stream) {
            $stream.Dispose()
        }
    }
}

function Get-ValidatedQualificationRecord {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Line,
        [Parameter(Mandatory = $true)]
        [string]$QualificationMode,
        [Parameter(Mandatory = $true)]
        [DateTime]$NotBeforeUtc,
        [Parameter(Mandatory = $true)]
        [int]$TimeoutSeconds
    )

    if (
        [string]::IsNullOrWhiteSpace($Line) -or
        [System.Text.Encoding]::UTF8.GetByteCount($Line) -gt (
            $maximumQualificationRecordBytes
        )
    ) {
        throw 'qualification_record_too_large'
    }
    try {
        $record = $Line | ConvertFrom-Json
    } catch {
        throw 'qualification_record_invalid'
    }
    if ($null -eq $record -or $record -isnot [pscustomobject]) {
        throw 'qualification_record_invalid'
    }
    Assert-NoSecretPropertyNames -Value $record
    $propertyNames = @($record.PSObject.Properties.Name)
    if ($propertyNames.Count -ne $allowedQualificationProperties.Count) {
        throw 'qualification_record_invalid'
    }
    foreach ($name in $allowedQualificationProperties) {
        if ($propertyNames -cnotcontains $name) {
            throw 'qualification_record_invalid'
        }
    }
    if (
        [string]$record.schema -cne $qualificationSchema -or
        [string]$record.mode -cne $QualificationMode -or
        [string]$record.qualification_id -cnotmatch '^[0-9a-f]{32}$' -or
        [string]$record.status -cnotin @('passed', 'failed') -or
        [string]$record.timestamp -cne [string]$record.ended_at_utc
    ) {
        throw 'qualification_record_invalid'
    }
    if ($record.status -ceq 'passed') {
        if (
            $null -ne $record.failure_reason -or
            $null -ne $record.failure_detail
        ) {
            throw 'qualification_record_invalid'
        }
    } else {
        if (
            [string]$record.failure_reason -cnotmatch (
                '^[a-z][a-z0-9_]{0,63}$'
            ) -or
            [string]$record.failure_detail -cnotmatch (
                '^[a-z][a-z0-9_]{0,63}$'
            ) -or
            [string]$record.failure_reason -match (
                '(?i)(authorization|bearer|credential|password|secret|token)'
            ) -or
            [string]$record.failure_detail -match (
                '(?i)(authorization|bearer|credential|password|secret|token)'
            )
        ) {
            throw 'qualification_record_invalid'
        }
    }
    try {
        $startedAt = [DateTimeOffset]::Parse(
            [string]$record.started_at_utc,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::AssumeUniversal
        ).UtcDateTime
        $endedAt = [DateTimeOffset]::Parse(
            [string]$record.ended_at_utc,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::AssumeUniversal
        ).UtcDateTime
        $duration = [double]$record.duration_seconds
    } catch {
        throw 'qualification_record_invalid'
    }
    if (
        $startedAt -lt $NotBeforeUtc.AddSeconds(-5) -or
        $endedAt -lt $startedAt -or
        $endedAt -gt [DateTime]::UtcNow.AddSeconds(5) -or
        [double]::IsNaN($duration) -or
        [double]::IsInfinity($duration) -or
        $duration -lt 0 -or
        $duration -gt ($TimeoutSeconds + 5)
    ) {
        throw 'qualification_record_invalid'
    }
    return $record
}

function Assert-OwnedTemporaryTask {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Task,
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [string]$TaskName,
        [Parameter(Mandatory = $true)]
        [string]$Description,
        [Parameter(Mandatory = $true)]
        [string]$Arguments
    )

    $effectiveTriggers = @(
        $Task.Triggers |
            Where-Object {
                $null -ne $_ -and
                $null -ne $_.CimClass -and
                -not [string]::IsNullOrWhiteSpace(
                    [string]$_.CimClass.CimClassName
                )
            }
    )
    if (
        $Task.TaskPath -cne '\' -or
        $Task.TaskName -cne $TaskName -or
        [string]$Task.Description -cne $Description -or
        -not (Test-IdentitySidEqual `
            -Identity ([string]$Task.Principal.UserId) `
            -ExpectedSid $Setup.target_user_sid) -or
        [string]$Task.Principal.LogonType -cne 'Interactive' -or
        [string]$Task.Principal.RunLevel -cne 'Highest' -or
        $effectiveTriggers.Count -ne 0
    ) {
        throw 'temporary_task_contract_mismatch'
    }
    $actions = @($Task.Actions)
    if (
        $actions.Count -ne 1 -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].Execute) `
            -Right $Setup.powershell) -or
        [string]$actions[0].Arguments -cne $Arguments -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].WorkingDirectory) `
            -Right $Setup.scripts_root)
    ) {
        throw 'temporary_task_contract_mismatch'
    }
}

function Get-OwnedTemporaryTask {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [string]$TaskName,
        [Parameter(Mandatory = $true)]
        [string]$Description,
        [Parameter(Mandatory = $true)]
        [string]$Arguments
    )

    $task = Get-ScheduledTask `
        -TaskPath '\' `
        -TaskName $TaskName `
        -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        throw 'temporary_task_missing'
    }
    Assert-OwnedTemporaryTask `
        -Task $task `
        -Setup $Setup `
        -TaskName $TaskName `
        -Description $Description `
        -Arguments $Arguments
    return $task
}

function Register-QualificationTask {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [string]$TaskName,
        [Parameter(Mandatory = $true)]
        [string]$Description,
        [Parameter(Mandatory = $true)]
        [string]$Arguments,
        [Parameter(Mandatory = $true)]
        [int]$TimeoutSeconds
    )

    $action = New-ScheduledTaskAction `
        -Execute $Setup.powershell `
        -Argument $Arguments `
        -WorkingDirectory $Setup.scripts_root
    $principal = New-ScheduledTaskPrincipal `
        -UserId $Setup.target_user `
        -LogonType Interactive `
        -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Seconds $TimeoutSeconds) `
        -MultipleInstances IgnoreNew
    $taskDefinition = New-ScheduledTask `
        -Action $action `
        -Principal $principal `
        -Settings $settings `
        -Description $Description
    Register-ScheduledTask `
        -TaskPath '\' `
        -TaskName $TaskName `
        -InputObject $taskDefinition |
            Out-Null
    return Get-OwnedTemporaryTask `
        -Setup $Setup `
        -TaskName $TaskName `
        -Description $Description `
        -Arguments $Arguments
}

function Remove-OwnedTemporaryTask {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [string]$TaskName,
        [Parameter(Mandatory = $true)]
        [string]$Description,
        [Parameter(Mandatory = $true)]
        [string]$Arguments
    )

    $task = Get-ScheduledTask `
        -TaskPath '\' `
        -TaskName $TaskName `
        -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        return
    }
    Assert-OwnedTemporaryTask `
        -Task $task `
        -Setup $Setup `
        -TaskName $TaskName `
        -Description $Description `
        -Arguments $Arguments

    $stopFailure = $null
    try {
        if ([string]$task.State -in @('Running', 'Queued')) {
            Stop-ScheduledTask `
                -TaskPath '\' `
                -TaskName $TaskName `
                -ErrorAction Stop
            $stopDeadline = [DateTime]::UtcNow.AddSeconds(15)
            do {
                Start-Sleep -Milliseconds 250
                $task = Get-OwnedTemporaryTask `
                    -Setup $Setup `
                    -TaskName $TaskName `
                    -Description $Description `
                    -Arguments $Arguments
            } while (
                [string]$task.State -in @('Running', 'Queued') -and
                [DateTime]::UtcNow -lt $stopDeadline
            )
            if ([string]$task.State -in @('Running', 'Queued')) {
                $stopFailure = 'temporary_task_stop_timeout'
            }
        }
    } catch {
        $stopFailure = ConvertTo-SanitizedInternalFailureDetail -ErrorRecord $_
    }

    $unregisterFailure = $null
    try {
        $task = Get-ScheduledTask `
            -TaskPath '\' `
            -TaskName $TaskName `
            -ErrorAction SilentlyContinue
        if ($null -ne $task) {
            Assert-OwnedTemporaryTask `
                -Task $task `
                -Setup $Setup `
                -TaskName $TaskName `
                -Description $Description `
                -Arguments $Arguments
            Unregister-ScheduledTask `
                -TaskPath '\' `
                -TaskName $TaskName `
                -Confirm:$false `
                -ErrorAction Stop
        }
        if ($null -ne (Get-ScheduledTask `
            -TaskPath '\' `
            -TaskName $TaskName `
            -ErrorAction SilentlyContinue
        )) {
            $unregisterFailure = 'temporary_task_unregister_failed'
        }
    } catch {
        $unregisterFailure = ConvertTo-SanitizedInternalFailureDetail `
            -ErrorRecord $_
    }

    if ($null -ne $unregisterFailure) {
        throw $unregisterFailure
    }
    if ($null -ne $stopFailure) {
        throw $stopFailure
    }
}

$launchId = [Guid]::NewGuid().ToString('N')
$temporaryTaskName = $temporaryTaskPrefix + $launchId
$temporaryTaskDescription = (
    'Temporary Innervision Phase 0 qualification launch ' + $launchId
)
$setup = $null
$taskArguments = $null
$taskRegistrationAttempted = $false
$mutex = $null
$mutexAcquired = $false
$recordLine = $null
$record = $null
$recordValidated = $false
$taskResult = $null
$operationFailed = $false
$failureReason = 'qualification_launch_failed'
$failureDetail = $null
$cleanupFailureDetail = $null

try {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw 'windows_required'
    }
    Assert-AdministratorOrSystem
    if (
        $Mode -cne 'NetworkOutage' -and
        $PSBoundParameters.ContainsKey('NetworkOutageSeconds')
    ) {
        throw 'network_duration_mode_mismatch'
    }

    $mutex = New-Object System.Threading.Mutex($false, $launcherMutexName)
    try {
        $mutexAcquired = $mutex.WaitOne([TimeSpan]::FromSeconds(1))
    } catch [System.Threading.AbandonedMutexException] {
        $mutexAcquired = $true
    }
    if (-not $mutexAcquired) {
        throw 'concurrent_qualification_launch'
    }

    $failureReason = 'setup_validation_failed'
    $setup = Get-ValidatedSetup -Root $installRoot
    $timeoutSeconds = [int]$modeTimeoutSeconds[$Mode]
    $taskArguments = Get-QualificationTaskArguments `
        -Setup $setup `
        -QualificationMode $Mode `
        -OutageSeconds $NetworkOutageSeconds
    $qualificationOffset = Get-QualificationFileCursor -Setup $setup
    $notBeforeUtc = [DateTime]::UtcNow

    $failureReason = 'temporary_task_registration_failed'
    $taskRegistrationAttempted = $true
    [void](Register-QualificationTask `
        -Setup $setup `
        -TaskName $temporaryTaskName `
        -Description $temporaryTaskDescription `
        -Arguments $taskArguments `
        -TimeoutSeconds $timeoutSeconds)

    $failureReason = 'qualification_task_start_failed'
    $startedAfter = [DateTime]::Now.AddSeconds(-2)
    Start-ScheduledTask -TaskPath '\' -TaskName $temporaryTaskName

    $failureReason = 'qualification_task_timeout'
    $deadlineUtc = [DateTime]::UtcNow.AddSeconds($timeoutSeconds)
    $taskCompleted = $false
    $completionWithoutRecordAt = $null
    do {
        Start-Sleep -Milliseconds 250
        $task = Get-OwnedTemporaryTask `
            -Setup $setup `
            -TaskName $temporaryTaskName `
            -Description $temporaryTaskDescription `
            -Arguments $taskArguments
        $taskInfo = Get-ScheduledTaskInfo `
            -TaskPath '\' `
            -TaskName $temporaryTaskName
        $candidateLine = Get-AppendedQualificationRecordLine `
            -Setup $setup `
            -Offset $qualificationOffset
        if ($null -ne $candidateLine) {
            $recordLine = $candidateLine
        }
        if (
            [DateTime]$taskInfo.LastRunTime -ge $startedAfter -and
            [string]$task.State -notin @('Running', 'Queued')
        ) {
            $taskCompleted = $true
            $taskResult = [int64]$taskInfo.LastTaskResult
            if ($null -eq $recordLine -and $null -eq $completionWithoutRecordAt) {
                $completionWithoutRecordAt = [DateTime]::UtcNow
            }
        }
        if (
            $taskCompleted -and
            $null -eq $recordLine -and
            $null -ne $completionWithoutRecordAt -and
            (
                [DateTime]::UtcNow - $completionWithoutRecordAt
            ).TotalSeconds -ge 5
        ) {
            throw 'qualification_record_missing'
        }
    } while (
        (-not $taskCompleted -or $null -eq $recordLine) -and
        [DateTime]::UtcNow -lt $deadlineUtc
    )
    if (-not $taskCompleted) {
        throw 'temporary_task_timeout'
    }
    if ($null -eq $recordLine) {
        throw 'qualification_record_missing'
    }

    $failureReason = 'qualification_record_validation_failed'
    $recordLine = Get-AppendedQualificationRecordLine `
        -Setup $setup `
        -Offset $qualificationOffset
    if ($null -eq $recordLine) {
        throw 'qualification_record_missing'
    }
    $record = Get-ValidatedQualificationRecord `
        -Line $recordLine `
        -QualificationMode $Mode `
        -NotBeforeUtc $notBeforeUtc `
        -TimeoutSeconds $timeoutSeconds
    if (
        ($record.status -ceq 'passed' -and $taskResult -ne 0) -or
        ($record.status -ceq 'failed' -and $taskResult -eq 0)
    ) {
        throw 'qualification_record_task_result_mismatch'
    }
    $recordValidated = $true
    if ($record.status -ceq 'failed') {
        $operationFailed = $true
        $failureReason = 'qualification_task_reported_failure'
        $failureDetail = [string]$record.failure_detail
    }
} catch {
    $operationFailed = $true
    $failureDetail = ConvertTo-SanitizedInternalFailureDetail -ErrorRecord $_
} finally {
    if (
        $taskRegistrationAttempted -and
        $null -ne $setup -and
        $null -ne $taskArguments
    ) {
        try {
            Remove-OwnedTemporaryTask `
                -Setup $setup `
                -TaskName $temporaryTaskName `
                -Description $temporaryTaskDescription `
                -Arguments $taskArguments
        } catch {
            $cleanupFailureDetail = ConvertTo-SanitizedInternalFailureDetail `
                -ErrorRecord $_
        }
    }
    if ($mutexAcquired -and $null -ne $mutex) {
        $mutex.ReleaseMutex()
    }
    if ($null -ne $mutex) {
        $mutex.Dispose()
    }
}

if ($recordValidated -and $null -ne $recordLine) {
    Write-Output $recordLine
}
if ($null -ne $cleanupFailureDetail) {
    throw (
        'Qualification launch failed: temporary_task_cleanup_failed (' +
        "$cleanupFailureDetail)"
    )
}
if ($operationFailed) {
    if ([string]::IsNullOrWhiteSpace($failureDetail)) {
        $failureDetail = 'external_operation_failed'
    }
    throw "Qualification launch failed: $failureReason ($failureDetail)"
}
