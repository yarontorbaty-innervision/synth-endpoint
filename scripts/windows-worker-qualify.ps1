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
Set-StrictMode -Version Latest

$installRoot = 'C:\qa\phase0-v3'
$setupSchema = 'innervision-phase0-windows-setup/v1'
$qualificationSchema = 'innervision-phase0-windows-qualification/v1'
$recoveryTimeoutSeconds = 119
$continuityTimeoutSeconds = 119
$heartbeatFreshnessSeconds = 45
$heartbeatFutureToleranceSeconds = 5
$faultTargetTimeoutSeconds = 119
$displayRecoveryTimeoutSeconds = 30
$workerTriggerDelaySeconds = 30
$workerTriggerDelayIso8601 = 'PT30S'
$qualifiedDisplayWidth = 1920
$qualifiedDisplayHeight = 1080
$firewallRulePrefix = 'InnervisionPhase0Qualification-'
$firewallPolicyStore = 'PersistentStore'
$internalFailureDetails = @(
    'administrator_required',
    'auth_expiry_qualification_failed',
    'console_session_transfer_timeout',
    'crash_recovery_timeout',
    'crash_recovery_too_slow',
    'deployment_or_qualification_running',
    'display_recovery_task_action_mismatch',
    'display_recovery_task_failed',
    'display_recovery_task_missing',
    'display_recovery_task_principal_mismatch',
    'display_recovery_task_timeout',
    'display_recovery_task_trigger_mismatch',
    'fault_target_changed',
    'fault_target_unavailable',
    'heartbeat_capture_continuity_failed',
    'heartbeat_continuity_failed',
    'install_root_invalid',
    'interactive_1920x1080_preflight_failed',
    'network_fault_cleanup_failed',
    'network_fault_rule_mismatch',
    'qualification_output_invalid',
    'qualification_temp_root_invalid',
    'qualified_desktop_path_invalid',
    'qualified_executable_invalid',
    'qualified_path_invalid',
    'qualified_path_reparse_point',
    'qualified_task_action_mismatch',
    'qualified_task_missing',
    'qualified_task_principal_mismatch',
    'qualified_task_trigger_mismatch',
    'rdp_capture_not_active',
    'rdp_disconnect_failed',
    'rdp_recovery_too_slow',
    'rdp_session_required',
    'retention_qualification_failed',
    'setup_identity_contract_invalid',
    'setup_path_contract_mismatch',
    'setup_record_invalid',
    'stale_firewall_cleanup_failed',
    'stale_firewall_rule_mismatch',
    'target_interactive_session_required',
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
        $Path.StartsWith('\\') -or
        -not (Test-Path -LiteralPath $Path -PathType $PathType)
    ) {
        throw 'qualified_path_invalid'
    }
    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $pathRoot = [System.IO.Path]::GetPathRoot($fullPath)
    $currentPath = $pathRoot
    $relativePath = $fullPath.Substring($pathRoot.Length)
    foreach ($segment in $relativePath.Split(
        [System.IO.Path]::DirectorySeparatorChar
    )) {
        if ([string]::IsNullOrWhiteSpace($segment)) {
            continue
        }
        $currentPath = Join-Path $currentPath $segment
        $component = Get-Item -LiteralPath $currentPath -Force
        if (
            ($component.Attributes -band (
                [System.IO.FileAttributes]::ReparsePoint
            )) -ne 0
        ) {
            throw 'qualified_path_reparse_point'
        }
    }
    $item = Get-Item -LiteralPath $Path -Force
    if (
        ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        throw 'qualified_path_reparse_point'
    }
    return $item.FullName
}

function Get-QualifiedSetup {
    param([Parameter(Mandatory = $true)][string]$Root)

    if (-not (Test-OrdinalPathEqual -Left $Root -Right 'C:\qa\phase0-v3')) {
        throw 'install_root_invalid'
    }
    $setupPath = Join-Path $Root 'setup.json'
    $setupFile = Assert-RequiredPath -Path $setupPath -PathType Leaf
    if ((Get-Item -LiteralPath $setupFile).Length -gt 1MB) {
        throw 'setup_record_invalid'
    }
    try {
        $setup = Get-Content -LiteralPath $setupFile -Raw -Encoding UTF8 |
            ConvertFrom-Json
    } catch {
        throw 'setup_record_invalid'
    }
    if (
        (Get-RequiredProperty -Object $setup -Name 'schema') -cne $setupSchema -or
        (Get-RequiredProperty -Object $setup -Name 'status') -cne 'installed'
    ) {
        throw 'setup_record_invalid'
    }

    $expected = [ordered]@{
        install_root = $Root
        active_root = (Join-Path $Root 'current')
        source_root = (Join-Path $Root 'current\source')
        catalog_root = (Join-Path $Root 'current\catalog')
        scripts_root = (Join-Path $Root 'current\scripts')
        venv_python = (Join-Path $Root 'current\venv\Scripts\python.exe')
        output_root = (Join-Path $Root 'output')
    }
    foreach ($name in $expected.Keys) {
        $actual = [string](Get-RequiredProperty -Object $setup -Name $name)
        if (-not (Test-OrdinalPathEqual -Left $actual -Right $expected[$name])) {
            throw 'setup_path_contract_mismatch'
        }
        $pathType = if ($name -eq 'venv_python') { 'Leaf' } else { 'Container' }
        [void](Assert-RequiredPath -Path $actual -PathType $pathType)
    }

    $launcher = Join-Path $expected.scripts_root 'windows-worker-run.ps1'
    $qualifier = Join-Path $expected.scripts_root 'windows-worker-qualify.ps1'
    [void](Assert-RequiredPath -Path $launcher -PathType Leaf)
    [void](Assert-RequiredPath -Path $qualifier -PathType Leaf)
    [void](Assert-RequiredPath `
        -Path (Join-Path $expected.catalog_root 'manifest.json') `
        -PathType Leaf)
    [void](Assert-RequiredPath `
        -Path (Join-Path $expected.source_root 'analyzer\analyzer\cli.py') `
        -PathType Leaf)

    $electron = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'electron_executable')
    $desktop = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'desktop_executable')
    $basePython = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'base_python')
    $electron = Assert-RequiredPath -Path $electron -PathType Leaf
    $desktop = Assert-RequiredPath -Path $desktop -PathType Leaf
    $basePython = Assert-RequiredPath -Path $basePython -PathType Leaf
    if (
        [System.IO.Path]::GetExtension($electron) -cne '.exe' -or
        [System.IO.Path]::GetExtension($desktop) -cne '.exe'
    ) {
        throw 'qualified_executable_invalid'
    }
    if ($desktop -cnotmatch (
        '(?i)^[A-Z]:\\Users\\[^\\]+\\AppData\\Local\\' +
        'InnervisionDesktop\\app-0\.3\.5\\Innervision Desktop\.exe$'
    )) {
        throw 'qualified_desktop_path_invalid'
    }

    $targetUser = [string](Get-RequiredProperty -Object $setup -Name 'target_user')
    $targetUserSid = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'target_user_sid')
    $translatedTargetUserSid = Get-TranslatedSidValue -Identity $targetUser
    $taskName = [string](Get-RequiredProperty -Object $setup -Name 'task_name')
    $displayRecoveryTaskName = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'display_recovery_task_name')
    $triggerDelay = Get-RequiredProperty `
        -Object $setup `
        -Name 'worker_trigger_delay_seconds'
    $targetEnvironment = [string](Get-RequiredProperty `
        -Object $setup `
        -Name 'target_environment')
    if (
        $targetUser -cnotmatch (
            '^[A-Za-z0-9._-]{1,64}\\[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$'
        ) -or
        $targetUserSid -cnotmatch (
            '^S-1-5-21-[0-9]+-[0-9]+-[0-9]+-[0-9]+$'
        ) -or
        $null -eq $translatedTargetUserSid -or
        -not $translatedTargetUserSid.Equals(
            $targetUserSid,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        $taskName -cnotmatch '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$' -or
        $displayRecoveryTaskName -cnotmatch (
            '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$'
        ) -or
        $displayRecoveryTaskName.Equals(
            $taskName,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        (
            $triggerDelay -isnot [int] -and
            $triggerDelay -isnot [long]
        ) -or
        [int]$triggerDelay -ne $workerTriggerDelaySeconds -or
        $targetEnvironment -cnotmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$' -or
        (Get-RequiredProperty -Object $setup -Name 'playback_mode') -cne (
            'deterministic'
        )
    ) {
        throw 'setup_identity_contract_invalid'
    }

    return [pscustomobject]@{
        install_root = $expected.install_root
        active_root = $expected.active_root
        source_root = $expected.source_root
        catalog_root = $expected.catalog_root
        scripts_root = $expected.scripts_root
        venv_python = $expected.venv_python
        base_python = $basePython
        output_root = $expected.output_root
        launcher = $launcher
        analyzer_source_root = (Join-Path $expected.source_root 'analyzer')
        electron_executable = $electron
        desktop_executable = $desktop
        target_user = $targetUser
        target_user_sid = $targetUserSid
        task_name = $taskName
        display_recovery_task_name = $displayRecoveryTaskName
        worker_trigger_delay_seconds = [int]$triggerDelay
        target_environment = $targetEnvironment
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

function Get-ExpectedTaskArguments {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $tokens = @(
        '-NoLogo',
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File', $Setup.launcher,
        '-CatalogRoot', $Setup.catalog_root,
        '-OutputRoot', $Setup.output_root,
        '-ManifestPath', (Join-Path $Setup.catalog_root 'manifest.json'),
        '-StopMarker', (Join-Path $Setup.output_root 'STOP'),
        '-ElectronExecutable', $Setup.electron_executable,
        '-DesktopExecutable', $Setup.desktop_executable,
        '-TargetEnvironment', $Setup.target_environment,
        '-PlaybackMode', 'deterministic',
        '-RandomSeed', '1',
        '-RecentHistoryCount', '12',
        '-PythonExecutable', $Setup.venv_python,
        '-AnalyzerSourceRoot', $Setup.analyzer_source_root
    )
    return (
        $tokens |
            ForEach-Object { ConvertTo-TaskActionArgument -Value ([string]$_) }
    ) -join ' '
}

function Get-QualifiedTask {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $task = Get-ScheduledTask `
        -TaskPath '\' `
        -TaskName $Setup.task_name `
        -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        throw 'qualified_task_missing'
    }
    if (
        $task.TaskPath -cne '\' -or
        $task.TaskName -cne $Setup.task_name -or
        -not (Test-IdentitySidEqual `
            -Identity ([string]$task.Principal.UserId) `
            -ExpectedSid $Setup.target_user_sid) -or
        [string]$task.Principal.LogonType -cne 'Interactive' -or
        [string]$task.Principal.RunLevel -cne 'Limited'
    ) {
        throw 'qualified_task_principal_mismatch'
    }
    $triggers = @($task.Triggers)
    if (
        $triggers.Count -ne 1 -or
        [string]$triggers[0].CimClass.CimClassName -cne (
            'MSFT_TaskLogonTrigger'
        ) -or
        -not (Test-IdentitySidEqual `
            -Identity ([string]$triggers[0].UserId) `
            -ExpectedSid $Setup.target_user_sid) -or
        [string]$triggers[0].Delay -cne $workerTriggerDelayIso8601
    ) {
        throw 'qualified_task_trigger_mismatch'
    }
    $actions = @($task.Actions)
    if ($actions.Count -ne 1) {
        throw 'qualified_task_action_mismatch'
    }
    $powerShell = Join-Path $env:SystemRoot (
        'System32\WindowsPowerShell\v1.0\powershell.exe'
    )
    $expectedArguments = Get-ExpectedTaskArguments -Setup $Setup
    if (
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].Execute) `
            -Right $powerShell) -or
        [string]$actions[0].Arguments -cne $expectedArguments -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].WorkingDirectory) `
            -Right $Setup.scripts_root)
    ) {
        throw 'qualified_task_action_mismatch'
    }
    return $task
}

function Get-QualifiedDisplayRecoveryTask {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $task = Get-ScheduledTask `
        -TaskPath '\' `
        -TaskName $Setup.display_recovery_task_name `
        -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        throw 'display_recovery_task_missing'
    }
    if (
        $task.TaskPath -cne '\' -or
        $task.TaskName -cne $Setup.display_recovery_task_name -or
        -not (Test-IdentitySidEqual `
            -Identity ([string]$task.Principal.UserId) `
            -ExpectedSid $Setup.target_user_sid) -or
        [string]$task.Principal.LogonType -cne 'Interactive' -or
        [string]$task.Principal.RunLevel -cne 'Limited'
    ) {
        throw 'display_recovery_task_principal_mismatch'
    }
    $triggers = @($task.Triggers)
    if (
        $triggers.Count -ne 1 -or
        [string]$triggers[0].CimClass.CimClassName -cne (
            'MSFT_TaskLogonTrigger'
        ) -or
        -not (Test-IdentitySidEqual `
            -Identity ([string]$triggers[0].UserId) `
            -ExpectedSid $Setup.target_user_sid) -or
        -not [string]::IsNullOrEmpty([string]$triggers[0].Delay)
    ) {
        throw 'display_recovery_task_trigger_mismatch'
    }
    $actions = @($task.Actions)
    $displaySwitch = Join-Path $env:SystemRoot 'System32\DisplaySwitch.exe'
    if (
        $actions.Count -ne 1 -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].Execute) `
            -Right $displaySwitch) -or
        [string]$actions[0].Arguments -cne '/external' -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$actions[0].WorkingDirectory) `
            -Right (Split-Path -Parent $displaySwitch))
    ) {
        throw 'display_recovery_task_action_mismatch'
    }
    return $task
}

function ConvertTo-UtcString {
    param([object]$Value)

    if ($null -eq $Value) {
        return $null
    }
    try {
        $timestamp = [DateTime]$Value
        if ($timestamp.Year -le 1) {
            return $null
        }
        return $timestamp.ToUniversalTime().ToString('o')
    } catch {
        return $null
    }
}

function Get-TaskSnapshot {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $task = Get-QualifiedTask -Setup $Setup
    $info = Get-ScheduledTaskInfo `
        -TaskPath '\' `
        -TaskName $Setup.task_name
    return [ordered]@{
        state = [string]$task.State
        last_task_result = [int64]$info.LastTaskResult
        last_run_time_utc = ConvertTo-UtcString -Value $info.LastRunTime
        next_run_time_utc = ConvertTo-UtcString -Value $info.NextRunTime
        missed_runs = [int64]$info.NumberOfMissedRuns
    }
}

function Get-DisplayRecoveryTaskSnapshot {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $task = Get-QualifiedDisplayRecoveryTask -Setup $Setup
    $info = Get-ScheduledTaskInfo `
        -TaskPath '\' `
        -TaskName $Setup.display_recovery_task_name
    return [ordered]@{
        name = $Setup.display_recovery_task_name
        state = [string]$task.State
        last_task_result = [int64]$info.LastTaskResult
        last_run_time_utc = ConvertTo-UtcString -Value $info.LastRunTime
    }
}

function Get-ExpectedRoleExecutable {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    $executable = switch ($Role) {
        'Worker' { [string]$Setup.venv_python }
        'Synth' { [string]$Setup.electron_executable }
        'Desktop' { [string]$Setup.desktop_executable }
    }
    return [string]$executable
}

function Get-ExactPathProcess {
    param(
        [Parameter(Mandatory = $true)]
        [int]$ProcessId,
        [Parameter(Mandatory = $true)]
        [string]$ExpectedExecutable,
        [Parameter(Mandatory = $true)]
        [int]$SessionId
    )

    if ($ProcessId -le 0 -or [string]::IsNullOrWhiteSpace($ExpectedExecutable)) {
        return $null
    }
    $processes = @(Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)
    if ($processes.Count -ne 1) {
        return $null
    }
    $process = $processes[0]
    try {
        $executablePath = [string]$process.Path
        $processSessionId = [int]$process.SessionId
    } catch {
        return $null
    }
    if (
        [string]::IsNullOrWhiteSpace($executablePath) -or
        $processSessionId -ne $SessionId -or
        -not (Test-OrdinalPathEqual `
            -Left $executablePath `
            -Right $ExpectedExecutable)
    ) {
        return $null
    }
    return $process
}

function Get-ExactRoleProcess {
    param(
        [Parameter(Mandatory = $true)]
        [int]$ProcessId,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    if ($Role -eq 'Worker') {
        foreach ($workerExecutable in @(
            [string]$Setup.venv_python,
            [string]$Setup.base_python
        )) {
            $workerProcess = Get-ExactPathProcess `
                -ProcessId $ProcessId `
                -ExpectedExecutable $workerExecutable `
                -SessionId (
                    [System.Diagnostics.Process]::GetCurrentProcess().SessionId
                )
            if ($null -ne $workerProcess) {
                return $workerProcess
            }
        }
        return $null
    }
    $expectedExecutable = Get-ExpectedRoleExecutable -Role $Role -Setup $Setup
    return Get-ExactPathProcess `
        -ProcessId $ProcessId `
        -ExpectedExecutable $expectedExecutable `
        -SessionId ([System.Diagnostics.Process]::GetCurrentProcess().SessionId)
}

function Get-HeartbeatProcessId {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Heartbeat,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role
    )

    $propertyName = switch ($Role) {
        'Worker' { 'worker_process_id' }
        'Synth' { 'synth_process_id' }
        'Desktop' { 'desktop_process_id' }
    }
    $candidate = Get-OptionalProperty -Object $Heartbeat -Name $propertyName
    if (-not (Test-PositiveProcessId -Value $candidate)) {
        return $null
    }
    return [int]$candidate
}

function Get-HeartbeatRoleProcess {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Heartbeat,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    if (-not (Test-HeartbeatRecord -Record $Heartbeat)) {
        return $null
    }
    if ($Role -eq 'Synth') {
        if (
            (Get-OptionalProperty -Object $Heartbeat -Name 'synth_alive') -ne $true
        ) {
            return $null
        }
    } elseif ($Role -eq 'Desktop') {
        if (
            (Get-OptionalProperty -Object $Heartbeat -Name 'desktop_alive') -ne $true
        ) {
            return $null
        }
    }
    $processId = Get-HeartbeatProcessId -Heartbeat $Heartbeat -Role $Role
    if ($null -eq $processId) {
        return $null
    }
    return Get-ExactRoleProcess `
        -ProcessId $processId `
        -Role $Role `
        -Setup $Setup
}

function Get-ProcessSnapshot {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $snapshot = [ordered]@{
        worker = @()
        synth = @()
        desktop = @()
    }
    $heartbeat = Get-LatestValidHeartbeat -Path (
        Join-Path $Setup.output_root 'heartbeat.jsonl'
    )
    if (
        $null -eq $heartbeat -or
        -not (Test-HeartbeatFresh -Heartbeat $heartbeat)
    ) {
        return $snapshot
    }
    foreach ($role in @('Worker', 'Synth', 'Desktop')) {
        $process = Get-HeartbeatRoleProcess `
            -Heartbeat $heartbeat `
            -Role $role `
            -Setup $Setup
        if ($null -ne $process) {
            $snapshot[$role.ToLowerInvariant()] = @([int]$process.Id)
        }
    }
    return $snapshot
}

function Get-OptionalProperty {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Object,
        [Parameter(Mandatory = $true)]
        [string]$Name
    )

    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) {
        return $null
    }
    return $property.Value
}

function ConvertFrom-JsonLine {
    param([AllowNull()][string]$Line)

    if ([string]::IsNullOrWhiteSpace($Line) -or $Line.Length -gt 1MB) {
        return $null
    }
    try {
        return $Line | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Get-RecordTimestampUtc {
    param([AllowNull()][object]$Record)

    if ($null -eq $Record) {
        return $null
    }
    $raw = Get-OptionalProperty -Object $Record -Name 'timestamp'
    if ($null -eq $raw) {
        return $null
    }
    try {
        $timestamp = [DateTimeOffset]::Parse(
            [string]$raw,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::AssumeUniversal
        )
        return $timestamp.UtcDateTime
    } catch {
        return $null
    }
}

function Test-PositiveProcessId {
    param([AllowNull()][object]$Value)

    return (
        ($Value -is [int] -or $Value -is [long]) -and
        [int64]$Value -gt 0 -and
        [int64]$Value -le [int]::MaxValue
    )
}

function Test-HeartbeatRecord {
    param([AllowNull()][object]$Record)

    if ($null -eq $Record -or $null -eq (Get-RecordTimestampUtc -Record $Record)) {
        return $false
    }
    $phaseProperty = $Record.PSObject.Properties['phase']
    if (
        $null -eq $phaseProperty -or
        $phaseProperty.Value -isnot [string] -or
        [string]::IsNullOrWhiteSpace([string]$phaseProperty.Value)
    ) {
        return $false
    }
    $workerProperty = $Record.PSObject.Properties['worker_process_id']
    if (
        $null -eq $workerProperty -or
        -not (Test-PositiveProcessId -Value $workerProperty.Value)
    ) {
        return $false
    }
    foreach ($propertyName in @('synth_process_id', 'desktop_process_id')) {
        $property = $Record.PSObject.Properties[$propertyName]
        if (
            $null -eq $property -or
            (
                $null -ne $property.Value -and
                -not (Test-PositiveProcessId -Value $property.Value)
            )
        ) {
            return $false
        }
    }
    foreach ($propertyName in @('synth_alive', 'desktop_alive')) {
        $property = $Record.PSObject.Properties[$propertyName]
        if ($null -eq $property -or $property.Value -isnot [bool]) {
            return $false
        }
    }
    $synthProcessId = Get-OptionalProperty `
        -Object $Record `
        -Name 'synth_process_id'
    if (
        (Get-OptionalProperty -Object $Record -Name 'synth_alive') -eq $true -and
        -not (Test-PositiveProcessId -Value $synthProcessId)
    ) {
        return $false
    }
    $desktopProcessId = Get-OptionalProperty `
        -Object $Record `
        -Name 'desktop_process_id'
    if (
        (Get-OptionalProperty -Object $Record -Name 'desktop_alive') -eq $true -and
        -not (Test-PositiveProcessId -Value $desktopProcessId)
    ) {
        return $false
    }
    return $true
}

function Get-LatestValidHeartbeat {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $null
    }
    $lines = @(Get-Content -LiteralPath $Path -Tail 256 -Encoding UTF8)
    for ($index = $lines.Count - 1; $index -ge 0; $index -= 1) {
        $record = ConvertFrom-JsonLine -Line $lines[$index]
        if ($null -ne $record -and (Test-HeartbeatRecord -Record $record)) {
            return $record
        }
    }
    return $null
}

function Test-HeartbeatFresh {
    param([Parameter(Mandatory = $true)][object]$Heartbeat)

    if (-not (Test-HeartbeatRecord -Record $Heartbeat)) {
        return $false
    }
    $timestamp = Get-RecordTimestampUtc -Record $Heartbeat
    $now = [DateTime]::UtcNow
    return (
        $timestamp -ge $now.AddSeconds(-$heartbeatFreshnessSeconds) -and
        $timestamp -le $now.AddSeconds($heartbeatFutureToleranceSeconds)
    )
}

function Get-FileCursor {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return [int64]0
    }
    return [int64](Get-Item -LiteralPath $Path).Length
}

function Get-AppendedJsonRecords {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [int64]$Offset
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return @()
    }
    $records = @()
    $stream = $null
    $reader = $null
    try {
        $stream = New-Object System.IO.FileStream(
            $Path,
            [System.IO.FileMode]::Open,
            [System.IO.FileAccess]::Read,
            (
                [System.IO.FileShare]::ReadWrite -bor
                [System.IO.FileShare]::Delete
            )
        )
        if ($stream.Length -lt $Offset) {
            return @()
        }
        [void]$stream.Seek($Offset, [System.IO.SeekOrigin]::Begin)
        $reader = New-Object System.IO.StreamReader(
            $stream,
            (New-Object System.Text.UTF8Encoding($false)),
            $true
        )
        while (-not $reader.EndOfStream) {
            $record = ConvertFrom-JsonLine -Line $reader.ReadLine()
            if ($null -ne $record) {
                $records += $record
            }
        }
    } finally {
        if ($null -ne $reader) {
            $reader.Dispose()
        } elseif ($null -ne $stream) {
            $stream.Dispose()
        }
    }
    return @($records)
}

function Initialize-DisplayReader {
    if ('InnervisionQualificationDisplay' -as [type]) {
        return
    }
    $null = Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class InnervisionQualificationDisplay {
    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int index);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr OpenInputDesktop(
        uint flags,
        bool inherit,
        uint desiredAccess
    );

    [DllImport("user32.dll")]
    private static extern bool CloseDesktop(IntPtr desktop);

    [DllImport("user32.dll")]
    private static extern IntPtr GetShellWindow();

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(
        IntPtr window,
        out uint processId
    );

    [DllImport("user32.dll")]
    private static extern uint GetDpiForSystem();

    [DllImport("kernel32.dll")]
    private static extern uint WTSGetActiveConsoleSessionId();

    public static int Width() { return GetSystemMetrics(0); }
    public static int Height() { return GetSystemMetrics(1); }
    public static int MonitorCount() { return GetSystemMetrics(80); }
    public static uint Dpi() { return GetDpiForSystem(); }
    public static uint ActiveConsoleSessionId() {
        return WTSGetActiveConsoleSessionId();
    }
    public static uint ShellProcessId() {
        IntPtr shellWindow = GetShellWindow();
        if (shellWindow == IntPtr.Zero) {
            return 0;
        }
        uint processId;
        GetWindowThreadProcessId(shellWindow, out processId);
        return processId;
    }
    public static bool InputDesktopAvailable() {
        const uint DESKTOP_READOBJECTS = 0x0001;
        const uint DESKTOP_SWITCHDESKTOP = 0x0100;
        IntPtr desktop = OpenInputDesktop(
            0,
            false,
            DESKTOP_READOBJECTS | DESKTOP_SWITCHDESKTOP
        );
        if (desktop == IntPtr.Zero) {
            return false;
        }
        CloseDesktop(desktop);
        return true;
    }
}
'@
}

function Get-UsbmmiddDiagnosticRecommendation {
    param([Parameter(Mandatory = $true)][int]$MonitorCount)

    if ($MonitorCount -gt 1) {
        return (
            'If the extra displays are known usbmmidd virtual monitors, run ' +
            'deviceinstaller64.exe enableidd 0 manually once per extra ' +
            'usbmmidd monitor until exactly one remains. Never disable an ' +
            'unknown or physical display.'
        )
    }
    if ($MonitorCount -lt 1) {
        return (
            'If usbmmidd is installed, run deviceinstaller64.exe enableidd 1 ' +
            'manually and verify that exactly one virtual monitor is active.'
        )
    }
    return $null
}

function Get-DisplaySessionSnapshot {
    Initialize-DisplayReader
    $sessionId = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
    $monitorCount = [InnervisionQualificationDisplay]::MonitorCount()
    $explorerPids = @()
    $shellProcessId = [int64](
        [InnervisionQualificationDisplay]::ShellProcessId()
    )
    if ($shellProcessId -gt 0 -and $shellProcessId -le [int]::MaxValue) {
        $explorerProcess = Get-ExactPathProcess `
            -ProcessId ([int]$shellProcessId) `
            -ExpectedExecutable (Join-Path $env:SystemRoot 'explorer.exe') `
            -SessionId $sessionId
        if ($null -ne $explorerProcess) {
            $explorerPids = @([int]$explorerProcess.Id)
        }
    }
    return [ordered]@{
        session_id = $sessionId
        session_name = [string]$env:SESSIONNAME
        active_console_session_id = [int64](
            [InnervisionQualificationDisplay]::ActiveConsoleSessionId()
        )
        explorer_pids = $explorerPids
        input_desktop_available = (
            [InnervisionQualificationDisplay]::InputDesktopAvailable()
        )
        primary_width = [InnervisionQualificationDisplay]::Width()
        primary_height = [InnervisionQualificationDisplay]::Height()
        monitor_count = $monitorCount
        system_dpi = [InnervisionQualificationDisplay]::Dpi()
        usbmmidd_recommendation = Get-UsbmmiddDiagnosticRecommendation `
            -MonitorCount $monitorCount
    }
}

function Get-DesktopRecordingRoot {
    if ([string]::IsNullOrWhiteSpace($env:APPDATA)) {
        return $null
    }
    $recordingRoot = Join-Path $env:APPDATA (
        'Innervision Desktop\innervision-capture\recordings'
    )
    if (-not (Test-Path -LiteralPath $recordingRoot -PathType Container)) {
        return $null
    }
    $rootItem = Get-Item -LiteralPath $recordingRoot -Force
    if (
        ($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
    ) {
        return $null
    }
    return $rootItem.FullName
}

function Get-FailedUploadSnapshot {
    $recordingRoot = Get-DesktopRecordingRoot
    if ($null -eq $recordingRoot) {
        return [ordered]@{
            discoverable = $false
            failed_files = $null
            scanned_directories = 0
            skipped_reparse_points = 0
            truncated = $false
        }
    }

    $queue = New-Object 'System.Collections.Generic.Queue[string]'
    $queue.Enqueue($recordingRoot)
    $failedFiles = 0
    $scanned = 0
    $skipped = 0
    $maximumDirectories = 20000
    while ($queue.Count -gt 0 -and $scanned -lt $maximumDirectories) {
        $directoryPath = $queue.Dequeue()
        $directory = Get-Item `
            -LiteralPath $directoryPath `
            -Force `
            -ErrorAction SilentlyContinue
        if ($null -eq $directory) {
            continue
        }
        if (
            ($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        ) {
            $skipped += 1
            continue
        }
        $scanned += 1
        $children = @(
            Get-ChildItem `
                -LiteralPath $directory.FullName `
                -Force `
                -ErrorAction SilentlyContinue
        )
        if ($directory.Name.Equals(
            'failed',
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            $failedFiles += @(
                $children | Where-Object { -not $_.PSIsContainer }
            ).Count
        }
        foreach ($child in @($children | Where-Object { $_.PSIsContainer })) {
            if (
                ($child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
            ) {
                $skipped += 1
            } else {
                $queue.Enqueue($child.FullName)
            }
        }
    }
    return [ordered]@{
        discoverable = $true
        failed_files = $failedFiles
        scanned_directories = $scanned
        skipped_reparse_points = $skipped
        truncated = ($queue.Count -gt 0)
    }
}

function Get-HostSnapshot {
    param([Parameter(Mandatory = $true)][object]$Setup)

    return [ordered]@{
        captured_at_utc = [DateTime]::UtcNow.ToString('o')
        task = Get-TaskSnapshot -Setup $Setup
        display_recovery_task = Get-DisplayRecoveryTaskSnapshot -Setup $Setup
        pids = Get-ProcessSnapshot -Setup $Setup
        display_session = Get-DisplaySessionSnapshot
        failed_uploads = Get-FailedUploadSnapshot
    }
}

function Assert-TargetUserSession {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    if (
        [string]::IsNullOrWhiteSpace($identity) -or
        -not $identity.Equals(
            $Setup.target_user,
            [System.StringComparison]::OrdinalIgnoreCase
        ) -or
        [System.Diagnostics.Process]::GetCurrentProcess().SessionId -le 0
    ) {
        throw 'target_interactive_session_required'
    }
}

function Assert-Administrator {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole(
        [System.Security.Principal.WindowsBuiltInRole]::Administrator
    )) {
        throw 'administrator_required'
    }
}

function Wait-ForConsoleSessionTransfer {
    param(
        [Parameter(Mandatory = $true)]
        [int]$SessionId,
        [Parameter(Mandatory = $true)]
        [DateTime]$DeadlineUtc
    )

    do {
        $snapshot = Get-DisplaySessionSnapshot
        if (
            [int]$snapshot.session_id -eq $SessionId -and
            [int]$snapshot.active_console_session_id -eq $SessionId -and
            $snapshot.input_desktop_available -eq $true -and
            @($snapshot.explorer_pids).Count -ge 1
        ) {
            return $snapshot
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $DeadlineUtc)
    throw 'console_session_transfer_timeout'
}

function Invoke-DisplayRecoveryTask {
    param([Parameter(Mandatory = $true)][object]$Setup)

    [void](Get-QualifiedDisplayRecoveryTask -Setup $Setup)
    $startedAfter = [DateTime]::Now.AddSeconds(-2)
    Start-ScheduledTask `
        -TaskPath '\' `
        -TaskName $Setup.display_recovery_task_name
    $deadline = [DateTime]::UtcNow.AddSeconds($displayRecoveryTimeoutSeconds)
    do {
        Start-Sleep -Milliseconds 250
        $task = Get-QualifiedDisplayRecoveryTask -Setup $Setup
        $info = Get-ScheduledTaskInfo `
            -TaskPath '\' `
            -TaskName $Setup.display_recovery_task_name
        if (
            [DateTime]$info.LastRunTime -ge $startedAfter -and
            $task.State -ne 'Running'
        ) {
            if ([int64]$info.LastTaskResult -ne 0) {
                throw 'display_recovery_task_failed'
            }
            return
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'display_recovery_task_timeout'
}

function Get-ProductionGuiDisplayPreflight {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $code = (
        'import sys; from analyzer.preflight import probe_gui_display; ' +
        'r=probe_gui_display(1920, 1080); print(r.to_json()); ' +
        'sys.exit(0 if r.passed else 2)'
    )
    $output = @(& $Setup.venv_python '-I' '-c' $code 2>$null)
    if ($LASTEXITCODE -notin @(0, 2) -or $output.Count -ne 1) {
        return $null
    }
    return ConvertFrom-JsonLine -Line ([string]$output[0])
}

function Test-Interactive1920x1080Preflight {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Snapshot,
        [AllowNull()]
        [object]$Probe,
        [Parameter(Mandatory = $true)]
        [int]$SessionId
    )

    if ($null -eq $Probe) {
        return $false
    }
    $details = Get-OptionalProperty -Object $Probe -Name 'details'
    if ($null -eq $details) {
        return $false
    }
    return (
        [int]$Snapshot.session_id -eq $SessionId -and
        [int]$Snapshot.active_console_session_id -eq $SessionId -and
        @($Snapshot.explorer_pids).Count -ge 1 -and
        $Snapshot.input_desktop_available -eq $true -and
        [int]$Snapshot.monitor_count -eq 1 -and
        [int]$Snapshot.primary_width -eq $qualifiedDisplayWidth -and
        [int]$Snapshot.primary_height -eq $qualifiedDisplayHeight -and
        (Get-OptionalProperty -Object $Probe -Name 'status') -ceq 'pass' -and
        (Get-OptionalProperty -Object $details -Name 'interactive') -eq $true -and
        [int](Get-OptionalProperty -Object $details -Name 'width') -eq (
            $qualifiedDisplayWidth
        ) -and
        [int](Get-OptionalProperty -Object $details -Name 'height') -eq (
            $qualifiedDisplayHeight
        )
    )
}

function Wait-ForInteractive1920x1080Preflight {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [int]$SessionId,
        [Parameter(Mandatory = $true)]
        [DateTime]$DeadlineUtc
    )

    do {
        $snapshot = Get-DisplaySessionSnapshot
        $probe = $null
        if (
            [int]$snapshot.primary_width -eq $qualifiedDisplayWidth -and
            [int]$snapshot.primary_height -eq $qualifiedDisplayHeight
        ) {
            $probe = Get-ProductionGuiDisplayPreflight -Setup $Setup
        }
        if (Test-Interactive1920x1080Preflight `
            -Snapshot $snapshot `
            -Probe $probe `
            -SessionId $SessionId
        ) {
            return [ordered]@{
                checked_at_utc = [DateTime]::UtcNow.ToString('o')
                display_session = $snapshot
                production_gui_preflight = $probe
            }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $DeadlineUtc)
    throw 'interactive_1920x1080_preflight_failed'
}

function Wait-ForFaultTarget {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    $deadline = [DateTime]::UtcNow.AddSeconds($faultTargetTimeoutSeconds)
    do {
        $heartbeat = Get-LatestValidHeartbeat -Path (
            Join-Path $Setup.output_root 'heartbeat.jsonl'
        )
        $fresh = (
            $null -ne $heartbeat -and
            (Test-HeartbeatFresh -Heartbeat $heartbeat)
        )
        $activeSynthAttempt = (
            $Role -cne 'Synth' -or
            (
                $fresh -and
                [string](Get-OptionalProperty `
                    -Object $heartbeat `
                    -Name 'phase') -ceq 'attempt_running'
            )
        )
        if ($fresh -and $activeSynthAttempt) {
            $process = Get-HeartbeatRoleProcess `
                -Heartbeat $heartbeat `
                -Role $Role `
                -Setup $Setup
            if ($null -ne $process) {
                return $process
            }
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'fault_target_unavailable'
}

function Stop-ExactRoleProcess {
    param(
        [Parameter(Mandatory = $true)]
        [int]$ProcessId,
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    $heartbeat = Get-LatestValidHeartbeat -Path (
        Join-Path $Setup.output_root 'heartbeat.jsonl'
    )
    $publishedProcessId = if ($null -ne $heartbeat) {
        Get-HeartbeatProcessId -Heartbeat $heartbeat -Role $Role
    } else {
        $null
    }
    $activeSynthAttempt = (
        $Role -cne 'Synth' -or
        (
            $null -ne $heartbeat -and
            [string](Get-OptionalProperty `
                -Object $heartbeat `
                -Name 'phase') -ceq 'attempt_running'
        )
    )
    if (
        $null -eq $heartbeat -or
        -not (Test-HeartbeatFresh -Heartbeat $heartbeat) -or
        -not $activeSynthAttempt -or
        $null -eq $publishedProcessId -or
        [int]$publishedProcessId -ne $ProcessId
    ) {
        throw 'fault_target_changed'
    }
    $process = Get-HeartbeatRoleProcess `
        -Heartbeat $heartbeat `
        -Role $Role `
        -Setup $Setup
    if ($null -eq $process -or [int]$process.Id -ne $ProcessId) {
        throw 'fault_target_changed'
    }
    Stop-Process -Id $ProcessId -Force -ErrorAction Stop
}

function Wait-ForCrashRecovery {
    param(
        [Parameter(Mandatory = $true)]
        [ValidateSet('Worker', 'Synth', 'Desktop')]
        [string]$Role,
        [Parameter(Mandatory = $true)]
        [int]$KilledProcessId,
        [Parameter(Mandatory = $true)]
        [DateTime]$FaultAtUtc,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    $deadline = $FaultAtUtc.AddSeconds($recoveryTimeoutSeconds)
    do {
        $heartbeat = Get-LatestValidHeartbeat -Path (
            Join-Path $Setup.output_root 'heartbeat.jsonl'
        )
        $heartbeatAt = Get-RecordTimestampUtc -Record $heartbeat
        $heartbeatIsNew = (
            $null -ne $heartbeatAt -and
            $heartbeatAt -gt $FaultAtUtc -and
            (Test-HeartbeatFresh -Heartbeat $heartbeat)
        )
        $recovered = $false
        if ($heartbeatIsNew) {
            $newId = Get-HeartbeatProcessId -Heartbeat $heartbeat -Role $Role
            $activeSynthAttempt = (
                $Role -cne 'Synth' -or
                [string](Get-OptionalProperty `
                    -Object $heartbeat `
                    -Name 'phase') -ceq 'attempt_running'
            )
            if (
                $null -ne $newId -and
                [int]$newId -ne $KilledProcessId -and
                $activeSynthAttempt
            ) {
                $recovered = $null -ne (Get-HeartbeatRoleProcess `
                    -Heartbeat $heartbeat `
                    -Role $Role `
                    -Setup $Setup)
            }
        }
        if ($recovered) {
            $seconds = (
                [DateTime]::UtcNow - $FaultAtUtc
            ).TotalSeconds
            if ($seconds -ge 120) {
                throw 'crash_recovery_too_slow'
            }
            return [Math]::Round($seconds, 3)
        }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'crash_recovery_timeout'
}

function Test-NewDesktopCaptureEvidence {
    param(
        [Parameter(Mandatory = $true)]
        [string]$RecordingRoot,
        [Parameter(Mandatory = $true)]
        [DateTime]$AfterUtc
    )

    if (
        [string]::IsNullOrWhiteSpace($RecordingRoot) -or
        -not (Test-Path -LiteralPath $RecordingRoot -PathType Container)
    ) {
        return $false
    }
    $activeRoot = Join-Path $RecordingRoot 'active'
    if (-not (Test-Path -LiteralPath $activeRoot -PathType Container)) {
        return $false
    }
    $queue = New-Object 'System.Collections.Generic.Queue[string]'
    $queue.Enqueue($activeRoot)
    $scanned = 0
    while ($queue.Count -gt 0 -and $scanned -lt 5000) {
        $path = $queue.Dequeue()
        $directory = Get-Item `
            -LiteralPath $path `
            -Force `
            -ErrorAction SilentlyContinue
        if (
            $null -eq $directory -or
            ($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        ) {
            continue
        }
        $scanned += 1
        foreach ($child in @(
            Get-ChildItem `
                -LiteralPath $directory.FullName `
                -Force `
                -ErrorAction SilentlyContinue
        )) {
            if ($child.PSIsContainer) {
                if (
                    ($child.Attributes -band (
                        [System.IO.FileAttributes]::ReparsePoint
                    )) -eq 0
                ) {
                    $queue.Enqueue($child.FullName)
                }
                continue
            }
            if (
                $child.LastWriteTimeUtc -gt $AfterUtc -and
                $child.Extension -in @('.jpg', '.jpeg', '.mp4', '.ts')
            ) {
                return $true
            }
        }
    }
    return $false
}

function Wait-ForContinuity {
    param(
        [Parameter(Mandatory = $true)]
        [DateTime]$AfterUtc,
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [DateTime]$DeadlineUtc = [DateTime]::MinValue,
        [switch]$RequireCapture,
        [switch]$RequireDesktop
    )

    $deadline = if ($DeadlineUtc -eq [DateTime]::MinValue) {
        $AfterUtc.AddSeconds($continuityTimeoutSeconds)
    } else {
        $DeadlineUtc
    }
    do {
        $heartbeat = Get-LatestValidHeartbeat -Path (
            Join-Path $Setup.output_root 'heartbeat.jsonl'
        )
        $heartbeatAt = Get-RecordTimestampUtc -Record $heartbeat
        $heartbeatContinued = (
            $null -ne $heartbeatAt -and
            $heartbeatAt -gt $AfterUtc -and
            (Test-HeartbeatFresh -Heartbeat $heartbeat)
        )
        $desktopContinued = -not $RequireDesktop
        if ($RequireDesktop -and $heartbeatContinued) {
            $desktopContinued = $null -ne (Get-HeartbeatRoleProcess `
                -Heartbeat $heartbeat `
                -Role Desktop `
                -Setup $Setup)
        }
        $captureContinued = -not $RequireCapture
        if ($RequireCapture) {
            $recordingRoot = Get-DesktopRecordingRoot
            if ($null -ne $recordingRoot) {
                $captureContinued = Test-NewDesktopCaptureEvidence `
                    -RecordingRoot $recordingRoot `
                    -AfterUtc $AfterUtc
            }
        }
        if ($heartbeatContinued -and $desktopContinued -and $captureContinued) {
            return [Math]::Round(
                ([DateTime]::UtcNow - $AfterUtc).TotalSeconds,
                3
            )
        }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($RequireCapture) {
        throw 'heartbeat_capture_continuity_failed'
    }
    throw 'heartbeat_continuity_failed'
}

function Remove-StaleQualificationFirewallRules {
    param([Parameter(Mandatory = $true)][object]$Setup)

    foreach ($rule in @(
        Get-NetFirewallRule `
            -PolicyStore $firewallPolicyStore `
            -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like ($firewallRulePrefix + '*') }
    )) {
        $filters = @(
            $rule |
                Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
        )
        if (
            $filters.Count -ne 1 -or
            -not (Test-OrdinalPathEqual `
                -Left ([string]$filters[0].Program) `
                -Right $Setup.desktop_executable)
        ) {
            throw 'stale_firewall_rule_mismatch'
        }
        Remove-NetFirewallRule `
            -PolicyStore $firewallPolicyStore `
            -Name $rule.Name
        $remainingActiveRule = Get-NetFirewallRule `
            -PolicyStore ActiveStore `
            -Name $rule.Name `
            -ErrorAction SilentlyContinue
        if ($null -ne $remainingActiveRule) {
            throw 'stale_firewall_cleanup_failed'
        }
    }
}

function Assert-QualificationFirewallRule {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [object]$Setup
    )

    $rule = Get-NetFirewallRule `
        -PolicyStore $firewallPolicyStore `
        -Name $Name `
        -ErrorAction SilentlyContinue
    $activeRule = Get-NetFirewallRule `
        -PolicyStore ActiveStore `
        -Name $Name `
        -ErrorAction SilentlyContinue
    $filters = @(
        $rule |
            Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
    )
    if (
        $null -eq $rule -or
        $null -eq $activeRule -or
        [string]$rule.Direction -cne 'Outbound' -or
        [string]$rule.Action -cne 'Block' -or
        [string]$rule.Enabled -cne 'True' -or
        $filters.Count -ne 1 -or
        -not (Test-OrdinalPathEqual `
            -Left ([string]$filters[0].Program) `
            -Right $Setup.desktop_executable)
    ) {
        throw 'network_fault_rule_mismatch'
    }
}

function Assert-SafeTemporaryTree {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Parent
    )

    if (-not (Test-PathContained -Path $Path -Parent $Parent)) {
        throw 'qualification_temp_root_invalid'
    }
    $queue = New-Object 'System.Collections.Generic.Queue[string]'
    $queue.Enqueue($Path)
    $scanned = 0
    while ($queue.Count -gt 0 -and $scanned -lt 1000) {
        $current = $queue.Dequeue()
        $item = Get-Item -LiteralPath $current -Force
        if (
            ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
            -not (Test-PathContained -Path $item.FullName -Parent $Parent)
        ) {
            throw 'qualification_temp_root_invalid'
        }
        $scanned += 1
        if ($item.PSIsContainer) {
            foreach ($child in @(
                Get-ChildItem -LiteralPath $item.FullName -Force
            )) {
                $queue.Enqueue($child.FullName)
            }
        }
    }
    if ($queue.Count -gt 0) {
        throw 'qualification_temp_root_invalid'
    }
}

function Invoke-DiskPressureQualification {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $qualificationRoot = Join-Path $Setup.install_root 'qualification-tmp'
    if (Test-Path -LiteralPath $qualificationRoot) {
        $rootItem = Get-Item -LiteralPath $qualificationRoot -Force
        if (
            -not $rootItem.PSIsContainer -or
            ($rootItem.Attributes -band (
                [System.IO.FileAttributes]::ReparsePoint
            )) -ne 0
        ) {
            throw 'qualification_temp_root_invalid'
        }
    } else {
        New-Item -ItemType Directory -Path $qualificationRoot | Out-Null
    }
    foreach ($staleTree in @(
        Get-ChildItem `
            -LiteralPath $qualificationRoot `
            -Directory `
            -Force `
            -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -cmatch '^retention-[0-9a-f]{32}$' }
    )) {
        if (
            ($staleTree.Attributes -band (
                [System.IO.FileAttributes]::ReparsePoint
            )) -ne 0 -or
            -not (Test-PathContained `
                -Path $staleTree.FullName `
                -Parent $qualificationRoot)
        ) {
            throw 'qualification_temp_root_invalid'
        }
        Assert-SafeTemporaryTree `
            -Path $staleTree.FullName `
            -Parent $qualificationRoot
        Remove-Item -LiteralPath $staleTree.FullName -Recurse -Force
    }
    $testRoot = Join-Path $qualificationRoot (
        'retention-' + [Guid]::NewGuid().ToString('N')
    )
    $scriptPath = $testRoot + '.py'
    try {
        New-Item -ItemType Directory -Path $testRoot | Out-Null
        foreach ($name in @('old-a', 'old-b')) {
            $directory = Join-Path $testRoot $name
            New-Item -ItemType Directory -Path $directory | Out-Null
            [System.IO.File]::WriteAllBytes(
                (Join-Path $directory 'tiny.bin'),
                (New-Object byte[] 2048)
            )
        }
        $code = @'
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from analyzer.worker import prune_output_retention

result = prune_output_retention(
    Path(sys.argv[1]),
    now=datetime.now(timezone.utc),
    max_age_seconds=86400,
    max_bytes=1024,
)
print(json.dumps({
    "deleted_count": len(result.deleted_names),
    "remaining_bytes": result.remaining_bytes,
    "skipped_symlinks": len(result.skipped_symlinks),
}, sort_keys=True))
'@
        [System.IO.File]::WriteAllText(
            $scriptPath,
            $code,
            (New-Object System.Text.UTF8Encoding($false))
        )
        $output = @(
            & $Setup.venv_python '-I' $scriptPath $testRoot 2>$null
        )
        if ($LASTEXITCODE -ne 0 -or $output.Count -ne 1) {
            throw 'retention_qualification_failed'
        }
        $result = ConvertFrom-JsonLine -Line ([string]$output[0])
        if (
            $null -eq $result -or
            [int](Get-RequiredProperty -Object $result -Name 'deleted_count') -lt 1 -or
            [int64](Get-RequiredProperty `
                -Object $result `
                -Name 'remaining_bytes') -gt 1024 -or
            [int](Get-RequiredProperty `
                -Object $result `
                -Name 'skipped_symlinks') -ne 0
        ) {
            throw 'retention_qualification_failed'
        }
        return [ordered]@{
            isolated = $true
            bytes_created = 4096
            byte_limit = 1024
            deleted_count = [int]$result.deleted_count
            remaining_bytes = [int64]$result.remaining_bytes
        }
    } finally {
        if (
            (Test-Path -LiteralPath $testRoot) -and
            (Test-PathContained -Path $testRoot -Parent $qualificationRoot)
        ) {
            Assert-SafeTemporaryTree `
                -Path $testRoot `
                -Parent $qualificationRoot
            Remove-Item -LiteralPath $testRoot -Recurse -Force
        }
        if (Test-Path -LiteralPath $scriptPath -PathType Leaf) {
            Remove-Item -LiteralPath $scriptPath -Force
        }
    }
}

function Invoke-AuthExpiryQualification {
    param([Parameter(Mandatory = $true)][object]$Setup)

    $qualificationRoot = Join-Path $Setup.install_root 'qualification-tmp'
    if (-not (Test-Path -LiteralPath $qualificationRoot)) {
        New-Item -ItemType Directory -Path $qualificationRoot | Out-Null
    }
    [void](Assert-RequiredPath -Path $qualificationRoot -PathType Container)
    $scriptPath = Join-Path $qualificationRoot (
        'auth-' + [Guid]::NewGuid().ToString('N') + '.py'
    )
    $code = @'
import sys

from analyzer.preflight import ProbeStatus, probe_target_auth

result = probe_target_auth(
    "https://qualification.invalid/auth",
    "INNERVISION_QUALIFICATION_ABSENT_TOKEN",
    environ={},
)
print(result.to_json())
sys.exit(
    0
    if result.status is ProbeStatus.FAIL and "http_status" not in result.details
    else 2
)
'@
    try {
        [System.IO.File]::WriteAllText(
            $scriptPath,
            $code,
            (New-Object System.Text.UTF8Encoding($false))
        )
        $output = @(& $Setup.venv_python '-I' $scriptPath 2>$null)
        if ($LASTEXITCODE -ne 0 -or $output.Count -ne 1) {
            throw 'auth_expiry_qualification_failed'
        }
        $result = ConvertFrom-JsonLine -Line ([string]$output[0])
        if (
            $null -eq $result -or
            (Get-RequiredProperty -Object $result -Name 'name') -cne 'target_auth' -or
            (Get-RequiredProperty -Object $result -Name 'status') -cne 'fail'
        ) {
            throw 'auth_expiry_qualification_failed'
        }
    } finally {
        if (Test-Path -LiteralPath $scriptPath -PathType Leaf) {
            Remove-Item -LiteralPath $scriptPath -Force
        }
    }
    return [ordered]@{
        expected_failure_observed = $true
        synthetic_environment_was_empty = $true
        live_auth_material_used = $false
        network_request_attempted = $false
    }
}

function Get-TelemetryDeltas {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [hashtable]$Cursors
    )

    $heartbeats = @(
        Get-AppendedJsonRecords `
            -Path (Join-Path $Setup.output_root 'heartbeat.jsonl') `
            -Offset $Cursors.heartbeat
    )
    $outcomes = @(
        Get-AppendedJsonRecords `
            -Path (Join-Path $Setup.output_root 'outcomes.jsonl') `
            -Offset $Cursors.outcomes
    )
    $states = @(
        Get-AppendedJsonRecords `
            -Path (Join-Path $Setup.output_root 'state.jsonl') `
            -Offset $Cursors.state
    )
    $successful = @(
        $outcomes |
            Where-Object {
                (Get-OptionalProperty -Object $_ -Name 'status') -ceq 'success'
            }
    )
    $actionCount = 0
    $captureCount = 0
    foreach ($outcome in $successful) {
        $actions = Get-OptionalProperty -Object $outcome -Name 'action_count'
        $captures = Get-OptionalProperty -Object $outcome -Name 'screenshot_count'
        if ($actions -is [int] -or $actions -is [long]) {
            $actionCount += [int64]$actions
        }
        if ($captures -is [int] -or $captures -is [long]) {
            $captureCount += [int64]$captures
        }
    }
    return [ordered]@{
        heartbeat_records = $heartbeats.Count
        outcome_records = $outcomes.Count
        successful_outcomes = $successful.Count
        successful_actions = $actionCount
        successful_captures = $captureCount
        state_records = $states.Count
        fatal_events = @(
            $states |
                Where-Object {
                    (Get-OptionalProperty -Object $_ -Name 'event') -ceq (
                        'fatal_error'
                    )
                }
        ).Count
    }
}

function Write-QualificationRecord {
    param(
        [Parameter(Mandatory = $true)]
        [object]$Setup,
        [Parameter(Mandatory = $true)]
        [System.Collections.IDictionary]$Record
    )

    if (-not (Test-OrdinalPathEqual `
        -Left $Setup.output_root `
        -Right (Join-Path $installRoot 'output'))) {
        throw 'qualification_output_invalid'
    }
    $path = Join-Path $Setup.output_root 'qualification.jsonl'
    if (Test-Path -LiteralPath $path) {
        $item = Get-Item -LiteralPath $path -Force
        if (
            $item.PSIsContainer -or
            ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        ) {
            throw 'qualification_output_invalid'
        }
    }
    $line = ($Record | ConvertTo-Json -Depth 10 -Compress)
    $stream = $null
    $writer = $null
    try {
        $stream = New-Object System.IO.FileStream(
            $path,
            [System.IO.FileMode]::Append,
            [System.IO.FileAccess]::Write,
            [System.IO.FileShare]::Read
        )
        $writer = New-Object System.IO.StreamWriter(
            $stream,
            (New-Object System.Text.UTF8Encoding($false))
        )
        $writer.WriteLine($line)
        $writer.Flush()
        $stream.Flush($true)
    } finally {
        if ($null -ne $writer) {
            $writer.Dispose()
        } elseif ($null -ne $stream) {
            $stream.Dispose()
        }
    }
    return $line
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'windows_required'
}

$qualificationId = [Guid]::NewGuid().ToString('N')
$startedAtUtc = [DateTime]::UtcNow
$endedAtUtc = $startedAtUtc
$setup = $null
$before = $null
$after = $null
$deltas = $null
$fault = [ordered]@{
    injected = $false
    target_role = $null
    target_pid = $null
    bounded_seconds = $null
    recovery_seconds = $null
    cleanup_complete = $true
    details = $null
}
$status = 'failed'
$failureReason = 'qualification_failed'
$failureDetail = $null
$recordJson = $null
$mutex = $null
$mutexAcquired = $false

try {
    $mutex = New-Object System.Threading.Mutex(
        $false,
        'Global\InnervisionPhase0WorkerBootstrap'
    )
    try {
        $mutexAcquired = $mutex.WaitOne([TimeSpan]::FromSeconds(1))
    } catch [System.Threading.AbandonedMutexException] {
        $mutexAcquired = $true
    }
    if (-not $mutexAcquired) {
        throw 'deployment_or_qualification_running'
    }

    $failureReason = 'setup_record_validation_failed'
    $setup = Get-QualifiedSetup -Root $installRoot
    $failureReason = 'worker_task_validation_failed'
    [void](Get-QualifiedTask -Setup $setup)
    $failureReason = 'display_task_validation_failed'
    [void](Get-QualifiedDisplayRecoveryTask -Setup $setup)
    $failureReason = 'interactive_session_validation_failed'
    Assert-TargetUserSession -Setup $setup

    $heartbeatPath = Join-Path $setup.output_root 'heartbeat.jsonl'
    $outcomesPath = Join-Path $setup.output_root 'outcomes.jsonl'
    $statePath = Join-Path $setup.output_root 'state.jsonl'
    $cursors = @{
        heartbeat = Get-FileCursor -Path $heartbeatPath
        outcomes = Get-FileCursor -Path $outcomesPath
        state = Get-FileCursor -Path $statePath
    }
    $failureReason = 'worker_task_snapshot_failed'
    $beforeTask = Get-TaskSnapshot -Setup $setup
    $failureReason = 'display_task_snapshot_failed'
    $beforeDisplayTask = Get-DisplayRecoveryTaskSnapshot -Setup $setup
    $failureReason = 'process_snapshot_failed'
    $beforeProcesses = Get-ProcessSnapshot -Setup $setup
    $failureReason = 'display_session_snapshot_failed'
    $beforeDisplaySession = Get-DisplaySessionSnapshot
    $failureReason = 'upload_snapshot_failed'
    $beforeFailedUploads = Get-FailedUploadSnapshot
    $before = [ordered]@{
        timestamp = [DateTime]::UtcNow.ToString('o')
        task = $beforeTask
        display_recovery_task = $beforeDisplayTask
        pids = $beforeProcesses
        display_session = $beforeDisplaySession
        failed_uploads = $beforeFailedUploads
    }

    switch ($Mode) {
        'Snapshot' {
            $failureReason = 'snapshot_failed'
        }
        { $_ -in @('WorkerCrash', 'SynthCrash', 'DesktopCrash') } {
            $role = $Mode.Substring(0, $Mode.Length - 'Crash'.Length)
            $failureReason = 'fault_target_unavailable'
            $target = Wait-ForFaultTarget -Role $role -Setup $setup
            $targetPid = [int]$target.Id
            $faultAtUtc = [DateTime]::UtcNow
            $fault.target_role = $role.ToLowerInvariant()
            $fault.target_pid = $targetPid
            $fault.bounded_seconds = $recoveryTimeoutSeconds
            $fault.cleanup_complete = $false
            try {
                $failureReason = 'fault_injection_failed'
                Stop-ExactRoleProcess `
                    -ProcessId $targetPid `
                    -Role $role `
                    -Setup $setup
                $faultAtUtc = [DateTime]::UtcNow
                $fault.injected = $true
            } finally {
                if ($fault.injected) {
                    $failureReason = 'crash_recovery_failed'
                    $fault.recovery_seconds = Wait-ForCrashRecovery `
                        -Role $role `
                        -KilledProcessId $targetPid `
                        -FaultAtUtc $faultAtUtc `
                        -Setup $setup
                    $fault.cleanup_complete = $true
                }
            }
        }
        'RdpDisconnect' {
            $failureReason = 'rdp_disconnect_failed'
            Assert-Administrator
            $sessionId = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
            if (
                $sessionId -le 0 -or
                [string]$env:SESSIONNAME -cnotmatch '(?i)^RDP-'
            ) {
                throw 'rdp_session_required'
            }
            [void](Get-QualifiedDisplayRecoveryTask -Setup $setup)
            [void](Wait-ForFaultTarget -Role Desktop -Setup $setup)
            $recordingRoot = Get-DesktopRecordingRoot
            if (
                $null -eq $recordingRoot -or
                -not (Test-Path `
                    -LiteralPath (Join-Path $recordingRoot 'active') `
                    -PathType Container)
            ) {
                throw 'rdp_capture_not_active'
            }
            $tscon = Join-Path $env:SystemRoot 'System32\tscon.exe'
            [void](Assert-RequiredPath -Path $tscon -PathType Leaf)
            $faultAtUtc = [DateTime]::UtcNow
            $deadlineUtc = $faultAtUtc.AddSeconds($continuityTimeoutSeconds)
            $fault.target_role = 'rdp_session'
            $fault.bounded_seconds = $continuityTimeoutSeconds
            $fault.cleanup_complete = $false
            $null = & $tscon ([string]$sessionId) '/dest:console' 2>&1
            if ($LASTEXITCODE -ne 0) {
                throw 'rdp_disconnect_failed'
            }
            $fault.injected = $true
            $failureReason = 'rdp_console_transfer_failed'
            $consoleSnapshot = Wait-ForConsoleSessionTransfer `
                -SessionId $sessionId `
                -DeadlineUtc $deadlineUtc
            $failureReason = 'display_recovery_task_failed'
            Invoke-DisplayRecoveryTask -Setup $setup
            $failureReason = 'interactive_1920x1080_preflight_failed'
            $displayPreflight = Wait-ForInteractive1920x1080Preflight `
                -Setup $setup `
                -SessionId $sessionId `
                -DeadlineUtc $deadlineUtc
            $continuityAfterUtc = [DateTime]::UtcNow
            $fault.details = [ordered]@{
                transferred_to_console = $true
                console_transfer = $consoleSnapshot
                display_recovery_task_name = $setup.display_recovery_task_name
                display_preflight = $displayPreflight
                continuity_evidence_after_utc = $continuityAfterUtc.ToString('o')
            }
            $failureReason = 'rdp_continuity_failed'
            [void](Wait-ForContinuity `
                -AfterUtc $continuityAfterUtc `
                -Setup $setup `
                -DeadlineUtc $deadlineUtc `
                -RequireCapture `
                -RequireDesktop)
            $recoverySeconds = (
                [DateTime]::UtcNow - $faultAtUtc
            ).TotalSeconds
            if ($recoverySeconds -ge 120) {
                throw 'rdp_recovery_too_slow'
            }
            $fault.recovery_seconds = [Math]::Round($recoverySeconds, 3)
            $fault.cleanup_complete = $true
        }
        'NetworkOutage' {
            $failureReason = 'network_fault_failed'
            Assert-Administrator
            Remove-StaleQualificationFirewallRules -Setup $setup
            $desktopTarget = Wait-ForFaultTarget -Role Desktop -Setup $setup
            $ruleName = $firewallRulePrefix + $qualificationId
            $ruleCreated = $false
            $fault.target_role = 'desktop_network'
            $fault.target_pid = [int]$desktopTarget.Id
            $fault.bounded_seconds = $NetworkOutageSeconds
            try {
                New-NetFirewallRule `
                    -PolicyStore $firewallPolicyStore `
                    -Name $ruleName `
                    -DisplayName $ruleName `
                    -Direction Outbound `
                    -Action Block `
                    -Program $setup.desktop_executable `
                    -Profile Any `
                    -Enabled True |
                        Out-Null
                $ruleCreated = $true
                $fault.injected = $true
                Assert-QualificationFirewallRule `
                    -Name $ruleName `
                    -Setup $setup
                Start-Sleep -Seconds $NetworkOutageSeconds
            } finally {
                if ($ruleCreated) {
                    Remove-NetFirewallRule `
                        -PolicyStore $firewallPolicyStore `
                        -Name $ruleName `
                        -ErrorAction SilentlyContinue
                }
                $remainingRule = Get-NetFirewallRule `
                    -PolicyStore $firewallPolicyStore `
                    -Name $ruleName `
                    -ErrorAction SilentlyContinue
                $remainingActiveRule = Get-NetFirewallRule `
                    -PolicyStore ActiveStore `
                    -Name $ruleName `
                    -ErrorAction SilentlyContinue
                $fault.cleanup_complete = (
                    $null -eq $remainingRule -and
                    $null -eq $remainingActiveRule
                )
            }
            if (-not $fault.cleanup_complete) {
                throw 'network_fault_cleanup_failed'
            }
            $failureReason = 'network_recovery_failed'
            $recoveryStartedAt = [DateTime]::UtcNow
            $fault.recovery_seconds = Wait-ForContinuity `
                -AfterUtc $recoveryStartedAt `
                -Setup $setup `
                -RequireDesktop
        }
        'DiskPressure' {
            $failureReason = 'disk_pressure_qualification_failed'
            $fault.injected = $true
            $fault.target_role = 'isolated_retention_tree'
            $fault.details = Invoke-DiskPressureQualification -Setup $setup
        }
        'AuthExpiry' {
            $failureReason = 'auth_expiry_qualification_failed'
            $fault.injected = $true
            $fault.target_role = 'synthetic_target_auth_preflight'
            $fault.details = Invoke-AuthExpiryQualification -Setup $setup
        }
    }
    $status = 'passed'
    $failureReason = $null
} catch {
    $failureDetail = ConvertTo-SanitizedInternalFailureDetail -ErrorRecord $_
    if (
        [string]::IsNullOrWhiteSpace($failureReason) -or
        $failureReason -cnotmatch '^[a-z][a-z0-9_]{0,63}$'
    ) {
        $failureReason = 'qualification_failed'
    }
} finally {
    $endedAtUtc = [DateTime]::UtcNow
    if ($null -ne $setup) {
        try {
            $after = Get-HostSnapshot -Setup $setup
            $deltas = Get-TelemetryDeltas -Setup $setup -Cursors $cursors
        } catch {
            if ($status -eq 'passed') {
                $status = 'failed'
                $failureReason = 'post_snapshot_failed'
                $failureDetail = ConvertTo-SanitizedInternalFailureDetail `
                    -ErrorRecord $_
            }
        }
        $record = [ordered]@{
            schema = $qualificationSchema
            timestamp = $endedAtUtc.ToString('o')
            qualification_id = $qualificationId
            mode = $Mode
            status = $status
            failure_reason = $failureReason
            failure_detail = $failureDetail
            started_at_utc = $startedAtUtc.ToString('o')
            ended_at_utc = $endedAtUtc.ToString('o')
            duration_seconds = [Math]::Round(
                ($endedAtUtc - $startedAtUtc).TotalSeconds,
                3
            )
            before = $before
            after = $after
            deltas = $deltas
            fault = $fault
        }
        try {
            $recordJson = Write-QualificationRecord `
                -Setup $setup `
                -Record $record
        } catch {
            $status = 'failed'
            $failureReason = 'qualification_record_write_failed'
            $failureDetail = ConvertTo-SanitizedInternalFailureDetail `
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

if ($null -ne $recordJson) {
    Write-Output $recordJson
}
if ($status -ne 'passed') {
    if ([string]::IsNullOrWhiteSpace($failureDetail)) {
        $failureDetail = 'external_operation_failed'
    }
    throw "Qualification failed: $failureReason ($failureDetail)"
}
