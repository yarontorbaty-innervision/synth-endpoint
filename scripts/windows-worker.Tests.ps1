[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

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

function Read-ScriptContract {
    param([string]$Path)

    $tokens = $null
    $parseErrors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile(
        $Path,
        [ref]$tokens,
        [ref]$parseErrors
    )
    Assert-True (@($parseErrors).Count -eq 0) (
        "$([System.IO.Path]::GetFileName($Path)) parses without errors: " +
        (($parseErrors | ForEach-Object { $_.Message }) -join '; ')
    )
    return [pscustomobject]@{
        Ast = $ast
        Source = [System.IO.File]::ReadAllText($Path)
        ParameterNames = @(
            $ast.ParamBlock.Parameters |
                ForEach-Object { $_.Name.VariablePath.UserPath }
        )
    }
}

$launcher = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-run.ps1'
)
$register = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-register.ps1'
)
$bootstrap = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-bootstrap.ps1'
)
$rollback = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-rollback.ps1'
)
$qualifier = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-qualify.ps1'
)
$qualificationLauncher = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-worker-qualify-launch.ps1'
)
$fullscreen = Read-ScriptContract -Path (
    Join-Path $PSScriptRoot 'windows-synth-fullscreen.ps1'
)

$launcherRequiredParameters = @(
    'CatalogRoot',
    'OutputRoot',
    'ManifestPath',
    'StopMarker',
    'ElectronExecutable',
    'DesktopExecutable',
    'TargetEnvironment',
    'PlaybackMode',
    'GeminiModel',
    'VerifySampleRate',
    'RandomSeed',
    'RecentHistoryCount',
    'AnalyzerExecutable',
    'PythonExecutable',
    'AnalyzerSourceRoot'
)
foreach ($name in $launcherRequiredParameters) {
    Assert-True ($launcher.ParameterNames -contains $name) (
        "launcher parameter $name exists"
    )
}
foreach ($name in (
    $launcher.ParameterNames +
    $register.ParameterNames +
    $bootstrap.ParameterNames +
    $rollback.ParameterNames +
    $qualifier.ParameterNames +
    $qualificationLauncher.ParameterNames
)) {
    Assert-True (-not ($name -match (
        '(?i)(password|secret|credential|api.?key|token|bearer)'
    ))) "parameter $name cannot carry a credential value"
}
foreach ($contract in @($launcher, $register)) {
    Assert-True ($contract.Source.Contains(
        'function Test-ReservedTargetAuthEnvironmentVariable'
    )) 'target-auth reserved-name validation helper exists'
    foreach ($reservedName in @(
        'GEMINI_API_KEY',
        'OPENAI_API_KEY',
        'AWS_SECRET_ACCESS_KEY',
        'PYTHONUTF8',
        'PATH'
    )) {
        Assert-True ($contract.Source.Contains("'$reservedName'")) (
            "target authentication reserves $reservedName"
        )
    }
    Assert-True ($contract.Source.Contains(
        'child-runtime or provider credential name'
    )) 'reserved target-auth names fail before launcher or task activity'
}

$launcherSource = $launcher.Source
Assert-True ($launcherSource.Contains(
    "[string]`$TargetEnvironment = 'stage'"
)) 'launcher pins the explicit stage target by default'
Assert-True ($launcherSource.Contains(
    "[string]`$PlaybackMode = 'deterministic'"
)) 'launcher defaults to deterministic playback'
Assert-True ($launcherSource.Contains(
    '[double]$VerifySampleRate = 0.10'
)) 'launcher defaults verified sampling to ten percent'
Assert-True ($launcherSource.Contains('$VerifySampleRate -ne 0.10')) (
    'deterministic launcher accepts and ignores the ten-percent default'
)
Assert-True ($launcherSource.Contains('[int]$RandomSeed = 1')) (
    'launcher pins the deterministic random seed'
)
Assert-True ($launcherSource.Contains(
    "`$arguments = @('-m', 'analyzer.cli')"
)) 'launcher supports the Python analyzer source module'
Assert-True ($launcherSource.Contains("'worker',")) (
    'launcher invokes the worker command group'
)
Assert-True ($launcherSource.Contains("'run',")) (
    'launcher invokes the worker run command'
)
foreach ($option in @(
    '--catalog-root',
    '--output-root',
    '--manifest',
    '--stop-marker',
    '--electron-executable',
    '--desktop-executable',
    '--target-environment',
    '--playback-mode',
    '--random-seed',
    '--recent-history-count'
)) {
    Assert-True ($launcherSource.Contains("'$option'")) (
        "launcher passes canonical option $option"
    )
}
Assert-True ($launcherSource.Contains('$env:GEMINI_API_KEY')) (
    'verified launcher reads Gemini credentials only from the environment'
)
Assert-True ($launcherSource.Contains(
    "'--verify-sample-rate', `$VerifySampleRate.ToString"
)) 'verified launcher passes the configured sample rate explicitly'
Assert-True ($launcherSource.Contains(
    "[Environment]::GetEnvironmentVariable("
)) 'target-auth credential is inherited from its named environment variable'
Assert-True (-not ($launcherSource -match (
    '(?i)[''"]--(api.?key|gemini.?key|password|secret|bearer|token)[''"]'
))) 'launcher has no credential-valued command-line option'
Assert-True (-not ($launcherSource -match (
    '(?i)(Write-Host|Write-Output|Out-File|Set-Content|Start-Transcript).*arguments'
))) 'launcher never logs or persists its argv'
Assert-True ($launcherSource.Contains('& $validatedCommand @validatedArguments')) (
    'launcher invokes only the validated command snapshot'
)
Assert-True ($launcherSource.Contains('$LASTEXITCODE')) (
    'launcher captures the worker process exit status'
)
Assert-True ($launcherSource.Contains(
    "`$launcherRecordSchema = 'innervision-phase0-windows-launcher/v1'"
)) 'launcher restart telemetry uses a versioned schema'
Assert-True ($launcherSource.Contains("'launcher.jsonl'")) (
    'launcher restart telemetry stays under the validated output root'
)
foreach ($field in @(
    'exit_code = $ExitCode',
    'restart_count = $RestartCount',
    'backoff_seconds = $BackoffSeconds'
)) {
    Assert-True ($launcherSource.Contains($field)) (
        "launcher restart telemetry includes $field"
    )
}
Assert-True ($launcherSource.Contains('[System.IO.FileMode]::Append')) (
    'launcher restart telemetry is append-only'
)
Assert-True ($launcherSource.Contains('$stream.Flush($true)')) (
    'launcher restart telemetry is flushed through stable storage'
)
Assert-True ($launcherSource.Contains(
    '$initialRestartBackoffSeconds = 5'
)) 'launcher restart backoff begins at five seconds'
Assert-True ($launcherSource.Contains(
    '$maximumRestartBackoffSeconds = 60'
)) 'launcher restart backoff is capped at sixty seconds'
Assert-True ($launcherSource.Contains(
    'Start-Sleep -Milliseconds $sleepMilliseconds'
)) 'launcher restart sleep is interruptible at a subsecond cadence'
Assert-True ($launcherSource.Contains(
    'Test-StopRequested -Path $resolvedStopMarker'
)) 'launcher checks STOP before launch and after every child exit'
Assert-True ($launcherSource.Contains(
    '$restartBackoffSeconds * 2'
)) 'launcher uses exponential restart backoff'
$launcherLoopStart = $launcherSource.IndexOf('while ($true)')
$launcherSnapshot = $launcherSource.IndexOf(
    '$validatedArguments = [string[]]$arguments.Clone()'
)
$launcherInvocation = $launcherSource.IndexOf(
    '& $validatedCommand @validatedArguments'
)
Assert-True (
    $launcherSnapshot -ge 0 -and
    $launcherLoopStart -gt $launcherSnapshot -and
    $launcherInvocation -gt $launcherLoopStart
) 'launcher completes validation and snapshots config before retrying'
Assert-True ($launcherSource.Contains(
    "throw 'Windows worker launcher failed before the worker process started.'"
)) 'launcher does not retry a process that failed to start'
Assert-True (-not $launcherSource.Contains('exit $exitCode')) (
    'worker exits do not terminate the supervising launcher'
)
Assert-True ($launcherSource.Contains('exit 0')) (
    'STOP terminates the supervising launcher cleanly'
)
Assert-True (-not $launcherSource.Contains('System.Threading.Mutex')) (
    'launcher leaves single-worker exclusion to the Python worker lock'
)

$registerSource = $register.Source
Assert-True ($registerSource.Contains(
    '[double]$VerifySampleRate = 0.10'
)) 'registration defaults verified sampling to ten percent'
Assert-True ($registerSource.Contains('$VerifySampleRate -ne 0.10')) (
    'deterministic registration accepts the ten-percent default'
)
foreach ($name in @(
    'TaskName',
    'LauncherPath',
    'CatalogRoot',
    'OutputRoot',
    'StopMarker',
    'TargetEnvironment',
    'PlaybackMode'
)) {
    Assert-True ($register.ParameterNames -contains $name) (
        "registration parameter $name exists"
    )
}
Assert-True (-not ($register.ParameterNames -contains 'TaskArguments')) (
    'registration does not accept an opaque argument string'
)
Assert-True ($registerSource.Contains(
    '[System.Security.Principal.WindowsIdentity]::GetCurrent().Name'
)) 'registration resolves the current Windows user'
Assert-True ($registerSource.Contains(
    'New-ScheduledTaskTrigger -AtLogOn -User $currentUser'
)) 'task trigger is current-user at-logon'
Assert-True ($registerSource.Contains('-LogonType Interactive')) (
    'task principal uses the interactive-token ScheduledTasks enum'
)
Assert-True ($registerSource.Contains('-RunLevel Limited')) (
    'task does not request elevated execution'
)
Assert-True ($registerSource.Contains(
    '-ExecutionTimeLimit ([TimeSpan]::Zero)'
)) 'task execution duration is unlimited'
Assert-True ($registerSource.Contains('-RestartCount 999')) (
    'task has a persistent restart policy'
)
Assert-True ($registerSource.Contains(
    '-RestartInterval (New-TimeSpan -Minutes 1)'
)) 'task restart policy has a bounded interval'
Assert-True ($registerSource.Contains('-MultipleInstances IgnoreNew')) (
    'task scheduler prevents overlapping canonical launcher instances'
)
Assert-True ($registerSource.Contains(
    "Join-Path `$PSScriptRoot 'windows-worker-run.ps1'"
)) 'task action targets the canonical launcher'
Assert-True ($registerSource.Contains("'-File', `$resolvedLauncher")) (
    'task action executes the canonical launcher as a PowerShell file'
)
Assert-True ($registerSource.Contains(
    "'-VerifySampleRate', `$VerifySampleRate.ToString"
)) 'task action preserves the configured sample rate'
Assert-True ($registerSource.Contains(
    '-not [string]::IsNullOrEmpty($uri.Query)'
)) 'registration rejects credential-bearing target-auth query strings'
Assert-True (-not ($registerSource -match '(?i)-Password\b')) (
    'registration never supplies a task password'
)
Assert-True (-not ($registerSource -match '(?i)-Credential\b')) (
    'registration never accepts a credential object'
)
Assert-True (-not ($registerSource -match (
    '(?i)-LogonType\s+(ServiceAccount|S4U|Password)'
))) 'registration excludes non-interactive task logon modes'
Assert-True (-not ($registerSource -match (
    '(?i)[''"](SYSTEM|NT AUTHORITY\\SYSTEM)[''"]'
))) 'registration never selects the machine account'
$registrationCommand = $register.Ast.Find(
    {
        param($node)
        return (
            $node -is [System.Management.Automation.Language.CommandAst] -and
            $node.GetCommandName() -eq 'Register-ScheduledTask'
        )
    },
    $true
)
Assert-True ($null -ne $registrationCommand) (
    'Register-ScheduledTask command exists'
)
Assert-True (-not ($registrationCommand.Extent.Text -match (
    '(?i)\s-(User|Password)\b'
))) 'task registration does not override the interactive principal'

$bootstrapSource = $bootstrap.Source
foreach ($name in @(
    'SourceArchivePath',
    'SourceArchiveSha256',
    'CatalogArchivePath',
    'CatalogArchiveSha256',
    'Root',
    'PythonExecutable',
    'ElectronExecutable',
    'DesktopExecutable',
    'TargetUser',
    'TaskName',
    'DisplayRecoveryTaskName',
    'FullscreenTaskName',
    'FullscreenCropBottomPixels',
    'OldTaskName',
    'TargetEnvironment'
)) {
    Assert-True ($bootstrap.ParameterNames -contains $name) (
        "bootstrap parameter $name exists"
    )
}
Assert-True ($bootstrapSource.Contains(
    "[string]`$Root = 'C:\qa\phase0-v3'"
)) 'bootstrap uses the Phase 0 v3 install root'
Assert-True ($bootstrapSource.Contains(
    "[string]`$PythonExecutable = 'C:\Python312\python.exe'"
)) 'bootstrap uses the qualified Python 3.12 interpreter'
Assert-True ($bootstrapSource.Contains(
    '[string]$TargetUser = "$env:COMPUTERNAME\qaadmin"'
)) 'bootstrap defaults to the local qaadmin account'
Assert-True ($bootstrapSource.Contains(
    "[string]`$DisplayRecoveryTaskName = 'Innervision Display Recovery'"
)) 'bootstrap names the retained display recovery task'
Assert-True ($bootstrapSource.Contains(
    "[string]`$FullscreenTaskName = 'Innervision Synth Fullscreen'"
)) 'bootstrap names the Synth fullscreen task'
Assert-True ($bootstrapSource.Contains(
    '[int]$FullscreenCropBottomPixels = 200'
)) 'bootstrap defaults to cropping the operator-only control panel'
Assert-True ($bootstrapSource.Contains(
    "[string]`$TargetEnvironment = 'stage'"
)) 'bootstrap defaults to the explicit stage environment'

$sourceHashCall = $bootstrapSource.IndexOf(
    '$sourceHash = Assert-ArchiveHash'
)
$catalogHashCall = $bootstrapSource.IndexOf(
    '$catalogHash = Assert-ArchiveHash'
)
$firstExtractionCall = $bootstrapSource.IndexOf(
    'Expand-SafeZip `',
    $catalogHashCall
)
Assert-True ($sourceHashCall -ge 0) 'bootstrap verifies the source archive hash'
Assert-True ($catalogHashCall -gt $sourceHashCall) (
    'bootstrap verifies the catalog archive hash after the source hash'
)
Assert-True ($firstExtractionCall -gt $catalogHashCall) (
    'bootstrap verifies both hashes before extracting either archive'
)
foreach ($safetyContract in @(
    'function Assert-SafeZipEntryName',
    'ZIP archive contains a traversal entry.',
    '$Description contains a symbolic link.',
    '$Description contains duplicate ZIP paths.',
    '$maximumArchiveEntries',
    '$maximumArchiveBytes'
)) {
    Assert-True ($bootstrapSource.Contains($safetyContract)) (
        "bootstrap archive safety contract exists: $safetyContract"
    )
}

foreach ($directoryName in @(
    "'source'",
    "'catalog'",
    "'venv'",
    "'scripts'"
)) {
    Assert-True ($bootstrapSource.Contains($directoryName)) (
        "bootstrap stages the $directoryName directory"
    )
}
Assert-True ($bootstrapSource.Contains(
    'Move-Item -LiteralPath $stagePath -Destination $currentPath'
)) 'bootstrap promotes the complete staged bundle with one rename'
Assert-True ($bootstrapSource.Contains(
    'One same-volume rename promotes source, catalog, venv, and scripts together.'
)) 'bootstrap documents the atomic bundle boundary'
Assert-True ($bootstrapSource.Contains("'windows-worker-qualify.ps1'")) (
    'bootstrap stages the committed qualification harness'
)
Assert-True ($bootstrapSource.Contains(
    "'windows-worker-qualify-launch.ps1'"
)) 'bootstrap stages the committed qualification operator launcher'
Assert-True ($bootstrapSource.Contains("'scripts\summarize-worker-soak.py'")) (
    'bootstrap requires the committed soak summary in the source bundle'
)
Assert-True ($bootstrapSource.Contains(
    "'-I', '-m', 'venv', '--copies', `$stageVenv"
)) 'bootstrap creates an isolated staged virtual environment'
Assert-True ($bootstrapSource.Contains("'--isolated'")) (
    'bootstrap prevents pip from reading user or environment configuration'
)
Assert-True ($bootstrapSource.Contains(
    "'--index-url', 'https://pypi.org/simple'"
)) 'bootstrap uses an explicit credential-free package index'
foreach ($package in @(
    'click',
    'httpx',
    'numpy',
    'opencv-python',
    'pillow',
    'pydantic',
    'pyautogui',
    'pynput',
    'pyyaml'
)) {
    Assert-True ($bootstrapSource.Contains("'$package'")) (
        "bootstrap installs worker runtime package $package"
    )
}
Assert-True ($bootstrapSource.Contains(
    'from analyzer.worker import load_catalog_entries'
)) 'bootstrap validates catalogs through the production loader'
Assert-True ($bootstrapSource.Contains(
    "'innervision-static-variation-catalog/v1'"
)) 'bootstrap discovers only canonical variation-catalog archives'
Assert-True ($bootstrapSource.Contains(
    'Invoke-CatalogValidation'
)) 'bootstrap validates both staged and promoted catalog content'

$displayRegistrationFunction = $bootstrap.Ast.Find(
    {
        param($node)
        return (
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Register-DisplayRecoveryTask'
        )
    },
    $true
)
Assert-True ($null -ne $displayRegistrationFunction) (
    'bootstrap display recovery task registration function exists'
)
$displayRegistrationSource = $displayRegistrationFunction.Extent.Text
Assert-True ($displayRegistrationSource.Contains(
    '-Execute $DisplaySwitchExecutable'
)) 'display task runs the qualified system DisplaySwitch executable'
Assert-True ($displayRegistrationSource.Contains(
    "-Argument '/external'"
)) 'display task selects the external display'
Assert-True ($displayRegistrationSource.Contains(
    "New-ScheduledTaskTrigger -AtLogOn -User `$UserName"
)) 'display recovery task has a target-user at-logon trigger'
Assert-True ($displayRegistrationSource.Contains(
    '-UserId $UserName'
)) 'display recovery task uses the resolved target-user principal'
Assert-True ($displayRegistrationSource.Contains(
    '-LogonType Interactive'
)) 'display recovery task uses an interactive token'
Assert-True ($displayRegistrationSource.Contains(
    '-RunLevel Limited'
)) 'display recovery task runs without elevation'
Assert-True (-not ($displayRegistrationSource -match '(?i)-Password\b')) (
    'display recovery task never supplies a password'
)

$bootstrapRegistrationFunction = $bootstrap.Ast.Find(
    {
        param($node)
        return (
            $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
            $node.Name -eq 'Register-WorkerTask'
        )
    },
    $true
)
Assert-True ($null -ne $bootstrapRegistrationFunction) (
    'bootstrap worker task registration function exists'
)
$bootstrapRegistrationSource = $bootstrapRegistrationFunction.Extent.Text
Assert-True ($bootstrapRegistrationSource.Contains(
    "New-ScheduledTaskTrigger -AtLogOn -User `$UserName"
)) 'bootstrap task has a target-user at-logon trigger'
Assert-True ($bootstrapRegistrationSource.Contains(
    "`$trigger.Delay = 'PT30S'"
)) 'bootstrap delays worker logon startup by thirty seconds'
Assert-True ($bootstrapRegistrationSource.Contains(
    '-UserId $UserName'
)) 'bootstrap registers the resolved target user principal'
Assert-True ($bootstrapRegistrationSource.Contains(
    '-LogonType Interactive'
)) 'bootstrap uses an interactive-token task principal'
Assert-True ($bootstrapRegistrationSource.Contains(
    '-RunLevel Limited'
)) 'bootstrap task runs without elevation'
Assert-True ($bootstrapRegistrationSource.Contains(
    '-ExecutionTimeLimit ([TimeSpan]::Zero)'
)) 'bootstrap task execution duration is unlimited'
Assert-True ($bootstrapRegistrationSource.Contains('-RestartCount 999')) (
    'bootstrap task has a persistent restart policy'
)
Assert-True ($bootstrapRegistrationSource.Contains(
    '-RestartInterval (New-TimeSpan -Minutes 1)'
)) 'bootstrap task restart policy uses a bounded interval'
Assert-True ($bootstrapRegistrationSource.Contains(
    '-MultipleInstances IgnoreNew'
)) 'bootstrap prevents overlapping canonical launcher instances'
Assert-True ($bootstrapRegistrationSource.Contains(
    "'-PlaybackMode', 'deterministic'"
)) 'bootstrap task is pinned to deterministic playback'
Assert-True (-not ($bootstrapRegistrationSource -match (
    '(?i)[''"]-(GeminiModel|TargetAuthUrl|TargetAuthEnvironmentVariable|Password|Credential)[''"]'
))) 'bootstrap task action contains no credential or verified-mode option'
Assert-True (-not ($bootstrapRegistrationSource -match (
    '(?i)-LogonType\s+(ServiceAccount|S4U|Password)'
))) 'bootstrap excludes Session 0 and password-backed logon modes'
Assert-True (-not ($bootstrapRegistrationSource -match '(?i)-Password\b')) (
    'bootstrap never supplies a task password'
)
Assert-True ($bootstrapSource.Contains(
    'Stop-AndDisableTask -Name $OldTaskName -Required'
)) 'bootstrap stops and disables the retained legacy task'
Assert-True ($bootstrapSource.Contains(
    '$legacyProcessTreesStopped = Stop-LegacySynthProcesses'
)) 'bootstrap stops legacy synth process trees before worker cutover'
Assert-True ($bootstrapSource.Contains(
    '$canonicalWorkerTreesStopped = Stop-CanonicalWorkerProcesses'
)) 'bootstrap stops prior canonical worker trees before replacing source'
Assert-True ($bootstrapSource.Contains(
    'Enable-OldTask -Name $OldTaskName'
)) 'bootstrap re-enables the legacy task after any cutover failure'
Assert-True ($bootstrapSource.Contains(
    'Start-OldTask -Name $OldTaskName'
)) 'bootstrap restarts the legacy task after quiescing the new task'
Assert-True ($bootstrapSource.Contains(
    'Start-AndVerifyWorkerTask -Name $TaskName'
)) 'bootstrap starts and verifies the new interactive task'
Assert-True ($bootstrapSource.Contains(
    'Start-AndVerifyDisplayRecoveryTask -Name $DisplayRecoveryTaskName'
)) 'bootstrap runs and verifies display recovery before worker startup'
Assert-True ($bootstrapSource.Contains(
    'Start-AndVerifyFullscreenTask -Name $FullscreenTaskName'
)) 'bootstrap starts and verifies the fullscreen watcher'
Assert-True ($bootstrapSource.Contains(
    '-RepetitionInterval (New-TimeSpan -Minutes 1)'
)) 'bootstrap schedules fullscreen watcher recovery every minute'
Assert-True ($bootstrapSource.Contains(
    '-Trigger @($logonTrigger, $recoveryTrigger)'
)) 'bootstrap registers both logon and recovery fullscreen triggers'
$displayRegistrationCall = $bootstrapSource.IndexOf('Register-DisplayRecoveryTask `')
$displayStartCall = $bootstrapSource.IndexOf(
    'Start-AndVerifyDisplayRecoveryTask',
    $displayRegistrationCall
)
$fullscreenRegistrationCall = $bootstrapSource.IndexOf(
    'Register-FullscreenTask `',
    $displayStartCall
)
$fullscreenStartCall = $bootstrapSource.IndexOf(
    'Start-AndVerifyFullscreenTask',
    $fullscreenRegistrationCall
)
$workerRegistrationCall = $bootstrapSource.IndexOf(
    'Register-WorkerTask `',
    $fullscreenStartCall
)
$workerStartCall = $bootstrapSource.IndexOf(
    'Start-AndVerifyWorkerTask',
    $workerRegistrationCall
)
Assert-True (
    $displayRegistrationCall -ge 0 -and
    $displayStartCall -gt $displayRegistrationCall -and
    $fullscreenRegistrationCall -gt $displayStartCall -and
    $fullscreenStartCall -gt $fullscreenRegistrationCall -and
    $workerRegistrationCall -gt $fullscreenStartCall -and
    $workerStartCall -gt $workerRegistrationCall
) 'bootstrap starts display recovery and fullscreen before the worker'
Assert-True ($bootstrapSource.Contains(
    'Start-Sleep -Seconds $workerTriggerDelaySeconds'
)) 'bootstrap also delays its immediate worker start after display selection'
Assert-True (-not ($bootstrapSource -match 'Unregister-ScheduledTask')) (
    'bootstrap retains both scheduled task definitions'
)
Assert-True (-not ($bootstrapSource -match (
    '(?im)Write-(Host|Output).*?(sha|archive|argv|argument|secret|token|password)'
))) 'bootstrap logs contain no archive identity, argv, or credential material'
Assert-True ($bootstrapSource.Contains(
    "schema = `$setupSchema"
)) 'bootstrap emits a versioned setup JSON record'
Assert-True ($bootstrapSource.Contains(
    'Write-Output $setupOutput'
)) 'bootstrap emits non-secret setup JSON for extension status'
Assert-True ($bootstrapSource.Contains(
    "playback_mode = 'deterministic'"
)) 'setup JSON records deterministic mode'
Assert-True ($bootstrapSource.Contains(
    'display_recovery_task_name = $DisplayRecoveryTaskName'
)) 'setup JSON records the display recovery task name'
Assert-True ($bootstrapSource.Contains(
    'fullscreen_task_name = $FullscreenTaskName'
)) 'setup JSON records the fullscreen task name'
Assert-True ($bootstrapSource.Contains(
    'fullscreen_crop_bottom_pixels = $FullscreenCropBottomPixels'
)) 'setup JSON records the fullscreen crop contract'
Assert-True ($bootstrapSource.Contains(
    'worker_trigger_delay_seconds = $workerTriggerDelaySeconds'
)) 'setup JSON records the worker logon trigger delay'
Assert-True (-not ($bootstrapSource -match (
    '(?im)^\s*(source|catalog)_archive_path\s*='
))) 'setup JSON excludes local archive paths'

$rollbackSource = $rollback.Source
foreach ($name in @('TaskName', 'FullscreenTaskName', 'OldTaskName', 'Root')) {
    Assert-True ($rollback.ParameterNames -contains $name) (
        "rollback parameter $name exists"
    )
}
Assert-True ($rollbackSource.Contains(
    'Stop-AndDisableNewTask -Name $TaskName'
)) 'rollback stops and disables the new worker task'
Assert-True ($rollbackSource.Contains(
    'Stop-AndDisableNewTask -Name $FullscreenTaskName'
)) 'rollback stops and disables the fullscreen task'
Assert-True ($rollbackSource.Contains(
    'Stop-CanonicalWorkerProcesses -InstallRoot $Root'
)) 'rollback stops the canonical Python worker process tree'
Assert-True ($rollbackSource.Contains(
    'Enable-ScheduledTask `'
)) 'rollback re-enables the retained legacy task'
Assert-True ($rollbackSource.Contains(
    'Start-ScheduledTask -TaskPath ''\'' -TaskName $OldTaskName'
)) 'rollback starts the retained legacy task'
Assert-True (-not ($rollbackSource -match '(?i)-Password\b')) (
    'rollback never supplies a task password'
)
Assert-True (-not ($rollbackSource -match 'Unregister-ScheduledTask')) (
    'rollback retains both scheduled task definitions'
)
Assert-True ($rollbackSource.Contains(
    'display-recovery task is intentionally retained for legacy playback'
)) 'rollback explicitly retains display recovery for the legacy player'
Assert-True ($rollbackSource.Contains(
    'fullscreen task stays disabled for legacy playback'
)) 'rollback explicitly keeps fullscreen disabled for the legacy player'

$fullscreenSource = $fullscreen.Source
foreach ($name in @(
    'ElectronExecutable',
    'ProcessMarker',
    'VisibleWidth',
    'VisibleHeight',
    'CropBottomPixels',
    'PollMilliseconds',
    'LogPath'
)) {
    Assert-True ($fullscreen.ParameterNames -contains $name) (
        "fullscreen parameter $name exists"
    )
}
Assert-True ($fullscreenSource.Contains(
    '-Filter "Name = ''electron.exe''"'
)) 'fullscreen watcher limits discovery to Electron processes'
Assert-True ($fullscreenSource.Contains(
    '$_.ExecutablePath.Equals('
)) 'fullscreen watcher requires the exact configured Electron image'
Assert-True ($fullscreenSource.Contains(
    '[int]$_.SessionId -eq $sessionId'
)) 'fullscreen watcher requires the same interactive session'
Assert-True ($fullscreenSource.Contains(
    "[ValidateSet('synth-worker', 'synth-rotator')]"
)) 'fullscreen watcher allowlists canonical and regular markers'
Assert-True ($fullscreenSource.Contains(
    '[regex]::Escape($ProcessMarker)'
)) 'fullscreen watcher escapes the configured process marker'
Assert-True ($fullscreenSource.Contains(
    '-match $processMarkerPattern'
)) 'fullscreen watcher requires the configured exact Synth marker'
Assert-True ($fullscreenSource.Contains(
    '$firstApplication = -not $applied.ContainsKey($candidateId)'
)) 'fullscreen watcher continuously enforces an already-seen window'
Assert-True ($fullscreenSource.Contains(
    '::SetMenu('
)) 'fullscreen watcher removes the native Electron menu'
Assert-True ($fullscreenSource.Contains(
    '$windowHeight = $VisibleHeight + $CropBottomPixels'
)) 'fullscreen watcher crops operator controls below the visible display'
Assert-True (-not ($fullscreenSource -match (
    '(?im)Write-(Host|Output).*?(command|argv|secret|token|password)'
))) 'fullscreen watcher does not log commands or credentials'

$qualifierSource = $qualifier.Source
Assert-True ($qualifier.ParameterNames.Count -eq 2) (
    'qualification harness exposes only mode and bounded network duration'
)
foreach ($name in @('Mode', 'NetworkOutageSeconds')) {
    Assert-True ($qualifier.ParameterNames -contains $name) (
        "qualification parameter $name exists"
    )
}
foreach ($mode in @(
    'Snapshot',
    'WorkerCrash',
    'SynthCrash',
    'DesktopCrash',
    'RdpDisconnect',
    'NetworkOutage',
    'DiskPressure',
    'AuthExpiry'
)) {
    Assert-True ($qualifierSource.Contains("'$mode'")) (
        "qualification ValidateSet contains $mode"
    )
}
Assert-True ($qualifierSource.Contains(
    "[ValidateRange(1, 60)]"
)) 'network outage duration is capped at sixty seconds'
Assert-True ($qualifierSource.Contains(
    "`$installRoot = 'C:\qa\phase0-v3'"
)) 'qualification targets only the committed Phase 0 install root'
Assert-True ($qualifierSource.Contains(
    'Global\InnervisionPhase0WorkerBootstrap'
)) 'qualification excludes concurrent bootstrap and rollback mutations'
Assert-True ($qualifierSource.Contains(
    "function Get-ExpectedTaskArguments"
)) 'qualification reconstructs the exact committed task action'
Assert-True ($qualifierSource.Contains(
    "function Get-TranslatedSidValue"
)) 'qualification translates normalized task identities to SIDs'
Assert-True ($qualifierSource.Contains(
    "function Test-IdentitySidEqual"
)) 'qualification compares task principal and trigger identities by SID'
Assert-True ($qualifierSource.Contains(
    '-ExpectedSid $Setup.target_user_sid'
)) 'qualification uses the setup-record SID for task identity checks'
Assert-True ($qualifierSource.Contains(
    'function Get-LatestValidHeartbeat'
)) 'qualification reads only structurally valid worker heartbeats'
Assert-True ($qualifierSource.Contains(
    'function Get-HeartbeatRoleProcess'
)) 'qualification resolves every role from worker-authored PID telemetry'
Assert-True ($qualifierSource.Contains(
    'function Get-ExactPathProcess'
)) 'qualification has one exact-path and session validator'
Assert-True ($qualifierSource.Contains(
    'Get-Process -Id $ProcessId'
)) 'qualification performs bounded exact-PID process lookup'
Assert-True ($qualifierSource.Contains(
    '$executablePath = [string]$process.Path'
)) 'qualification reads the kernel-backed executable path'
Assert-True ($qualifierSource.Contains(
    '[string]::IsNullOrWhiteSpace($executablePath)'
)) 'qualification filters inaccessible protected processes'
Assert-True (-not ($qualifierSource -match '(?i)\bGet-CimInstance\b')) (
    'qualification never invokes WMI process discovery'
)
Assert-True (-not ($qualifierSource -match '(?i)\bWin32_Process\b')) (
    'qualification never queries the Win32 process provider'
)
Assert-True (-not ($qualifierSource -match '(?i)\bCommandLine\b')) (
    'qualification never trusts process command lines'
)
Assert-True (-not ($qualifierSource -match '(?i)Get-Process\s+-(Name|ProcessName)')) (
    'qualification never kills a process by broad image name'
)
Assert-True (-not ($qualifierSource -match '(?i)\btaskkill\b')) (
    'qualification never uses an unqualified taskkill target'
)
Assert-True ($qualifierSource.Contains(
    '$recoveryTimeoutSeconds = 119'
)) 'crash recovery deadline is strictly below two minutes'
Assert-True ($qualifierSource.Contains(
    '$faultTargetTimeoutSeconds = 119'
)) 'fault targeting waits through a bounded worker cooldown'
foreach ($propertyName in @(
    'worker_process_id',
    'synth_process_id',
    'desktop_process_id'
)) {
    Assert-True ($qualifierSource.Contains("'$propertyName'")) (
        "qualification consumes heartbeat PID field $propertyName"
    )
}
Assert-True ($qualifierSource.Contains(
    "'attempt_running'"
)) 'Synth targeting waits for a fresh active attempt'
Assert-True ($qualifierSource.Contains(
    'Stop-Process -Id $ProcessId -Force'
)) 'fault injection kills only a revalidated exact PID'
$crashRecoveryStart = $qualifierSource.IndexOf(
    'function Wait-ForCrashRecovery'
)
$crashRecoveryEnd = $qualifierSource.IndexOf(
    'function Test-NewDesktopCaptureEvidence',
    $crashRecoveryStart
)
$crashRecoverySource = $qualifierSource.Substring(
    $crashRecoveryStart,
    $crashRecoveryEnd - $crashRecoveryStart
)
Assert-True (-not $crashRecoverySource.Contains('Start-ScheduledTask')) (
    'crash recovery observes the canonical wrapper without restarting its task'
)
Assert-True (-not $qualifierSource.Contains(
    'Start-QualifiedWorkerTaskIfNeeded'
)) 'qualification has no manual worker-task recovery helper'
foreach ($failureStage in @(
    'setup_record_validation_failed',
    'worker_task_validation_failed',
    'display_task_validation_failed',
    'interactive_session_validation_failed',
    'worker_task_snapshot_failed',
    'display_task_snapshot_failed',
    'process_snapshot_failed',
    'display_session_snapshot_failed',
    'upload_snapshot_failed'
)) {
    Assert-True ($qualifierSource.Contains("'$failureStage'")) (
        "qualification preserves failure stage $failureStage"
    )
}
Assert-True ($qualifierSource.Contains(
    "System32\tscon.exe"
)) 'RDP qualification transfers the target session to the console'
Assert-True ($qualifierSource.Contains(
    "'/dest:console'"
)) 'RDP qualification names the console destination explicitly'
Assert-True (-not ($qualifierSource.Contains(
    "System32\tsdiscon.exe"
))) 'RDP qualification does not abandon the target session as disconnected'
Assert-True (-not ($qualifierSource -match '(?i)\blogoff(?:\.exe)?\b')) (
    'RDP qualification never logs off the worker session'
)
Assert-True ($qualifierSource.Contains(
    "function Get-QualifiedDisplayRecoveryTask"
)) 'qualification validates the exact retained display task'
Assert-True ($qualifierSource.Contains(
    "System32\DisplaySwitch.exe"
)) 'qualification pins display recovery to the system executable'
Assert-True ($qualifierSource.Contains(
    "[string]`$actions[0].Arguments -cne '/external'"
)) 'qualification requires the external-display action'
Assert-True ($qualifierSource.Contains(
    "`$workerTriggerDelayIso8601 = 'PT30S'"
)) 'qualification requires the delayed worker trigger'
Assert-True ($qualifierSource.Contains(
    'function Wait-ForInteractive1920x1080Preflight'
)) 'RDP qualification has a bounded interactive display preflight'
Assert-True ($qualifierSource.Contains(
    'from analyzer.preflight import probe_gui_display'
)) 'RDP qualification reuses the production fail-closed GUI probe'
Assert-True ($qualifierSource.Contains(
    '$qualifiedDisplayWidth = 1920'
)) 'RDP qualification requires 1920 display width'
Assert-True ($qualifierSource.Contains(
    '$qualifiedDisplayHeight = 1080'
)) 'RDP qualification requires 1080 display height'
Assert-True ($qualifierSource.Contains(
    '[int]$Snapshot.active_console_session_id -eq $SessionId'
)) 'display preflight requires ownership of the active console'
Assert-True ($qualifierSource.Contains(
    '[int]$Snapshot.monitor_count -eq 1'
)) 'display preflight requires exactly one active display'
$rdpBlockStart = $qualifierSource.IndexOf("'RdpDisconnect' {")
$rdpBlockEnd = $qualifierSource.IndexOf("'NetworkOutage' {", $rdpBlockStart)
$rdpBlock = $qualifierSource.Substring(
    $rdpBlockStart,
    $rdpBlockEnd - $rdpBlockStart
)
$tsconCall = $rdpBlock.IndexOf('$null = & $tscon')
$consoleTransferWait = $rdpBlock.IndexOf('Wait-ForConsoleSessionTransfer')
$displayRecoveryCall = $rdpBlock.IndexOf('Invoke-DisplayRecoveryTask')
$displayPreflightCall = $rdpBlock.IndexOf(
    'Wait-ForInteractive1920x1080Preflight'
)
$continuityCall = $rdpBlock.IndexOf('Wait-ForContinuity')
Assert-True (
    $tsconCall -ge 0 -and
    $consoleTransferWait -gt $tsconCall -and
    $displayRecoveryCall -gt $consoleTransferWait -and
    $displayPreflightCall -gt $displayRecoveryCall -and
    $continuityCall -gt $displayPreflightCall
) 'RDP qualification restores console/display before judging continuity'
Assert-True ($rdpBlock.Contains(
    '-AfterUtc $continuityAfterUtc'
)) 'RDP continuity evidence must be newer than display preflight'
Assert-True ($qualifierSource.Contains(
    'function Get-UsbmmiddDiagnosticRecommendation'
)) 'qualification reports a usbmmidd monitor-count recommendation'
Assert-True ($qualifierSource.Contains(
    'deviceinstaller64.exe enableidd 0 manually'
)) 'qualification recommends manual usbmmidd reduction only'
foreach ($startupSource in @(
    $launcher.Source,
    $register.Source,
    $bootstrapSource,
    $rollbackSource
)) {
    Assert-True (-not ($startupSource.Contains('deviceinstaller64'))) (
        'normal startup and rollback never mutate usbmmidd displays'
    )
}
Assert-True (-not ($qualifierSource -match (
    '(?im)^\s*(?:&|Start-Process)\s+.*deviceinstaller'
))) 'qualification reports but never executes usbmmidd mutation commands'
Assert-True ($qualifierSource.Contains(
    '-Program $setup.desktop_executable'
)) 'network rule is scoped to the qualified Desktop executable'
Assert-True ($qualifierSource.Contains(
    "`$firewallPolicyStore = 'PersistentStore'"
)) 'network rule uses a writable store with explicit removal'
Assert-True ($qualifierSource.Contains(
    '-PolicyStore ActiveStore'
)) 'network qualification verifies effective policy activation and cleanup'
Assert-True ($qualifierSource.Contains(
    'Remove-NetFirewallRule'
)) 'network rule has explicit cleanup'
Assert-True ($qualifierSource.Contains(
    'from analyzer.worker import prune_output_retention'
)) 'disk qualification invokes production worker retention'
Assert-True ($qualifierSource.Contains(
    '(New-Object byte[] 2048)'
)) 'disk qualification creates only tiny bounded fixtures'
Assert-True ($qualifierSource.Contains(
    '"INNERVISION_QUALIFICATION_ABSENT_TOKEN",environ={}'
)) 'auth qualification supplies an explicitly empty synthetic environment'
Assert-True ($qualifierSource.Contains(
    "`$qualificationSchema = 'innervision-phase0-windows-qualification/v1'"
)) 'qualification telemetry has a versioned non-secret schema'
Assert-True ($qualifierSource.Contains(
    '[System.IO.FileMode]::Append'
)) 'qualification telemetry is append-only JSONL'
Assert-True ($qualifierSource.Contains(
    'failure_detail = $failureDetail'
)) 'qualification telemetry includes sanitized internal failure detail'
Assert-True ($qualifierSource.Contains(
    'function ConvertTo-SanitizedInternalFailureDetail'
)) 'qualification has a closed failure-detail sanitizer'
Assert-True ($qualifierSource.Contains(
    "return 'external_operation_failed'"
)) 'qualification suppresses external exception details'

$qualificationLauncherSource = $qualificationLauncher.Source
Assert-True ($qualificationLauncher.ParameterNames.Count -eq 2) (
    'qualification operator launcher exposes only mode and network duration'
)
foreach ($name in @('Mode', 'NetworkOutageSeconds')) {
    Assert-True ($qualificationLauncher.ParameterNames -contains $name) (
        "qualification operator launcher parameter $name exists"
    )
}
foreach ($mode in @(
    'Snapshot',
    'WorkerCrash',
    'SynthCrash',
    'DesktopCrash',
    'RdpDisconnect',
    'NetworkOutage',
    'DiskPressure',
    'AuthExpiry'
)) {
    Assert-True ($qualificationLauncherSource.Contains("'$mode'")) (
        "qualification operator launcher ValidateSet contains $mode"
    )
}
Assert-True ($qualificationLauncherSource.Contains(
    "[ValidateRange(1, 60)]"
)) 'qualification operator launcher caps network duration at sixty seconds'
Assert-True ($qualificationLauncherSource.Contains(
    "`$installRoot = 'C:\qa\phase0-v3'"
)) 'qualification operator launcher pins the installed Phase 0 root'
Assert-True ($qualificationLauncherSource.Contains(
    "`$setupSchema = 'innervision-phase0-windows-setup/v1'"
)) 'qualification operator launcher validates the installed setup schema'
Assert-True ($qualificationLauncherSource.Contains(
    'function Assert-RequiredPath'
)) 'qualification operator launcher validates every required path'
Assert-True ($qualificationLauncherSource.Contains(
    '[System.IO.FileAttributes]::ReparsePoint'
)) 'qualification operator launcher rejects reparse-point path components'
Assert-True ($qualificationLauncherSource.Contains(
    'function Assert-NoSecretPropertyNames'
)) 'qualification operator launcher rejects secret-bearing setup fields'
Assert-True ($qualificationLauncherSource.Contains(
    "'target_user_sid'"
)) 'qualification operator launcher requires the validated target-user SID'
Assert-True ($qualificationLauncherSource.Contains(
    'Global\InnervisionPhase0QualificationLaunch'
)) 'qualification operator launcher serializes concurrent launch attempts'
Assert-True ($qualificationLauncherSource.Contains(
    '$identity.User.Value -ceq ''S-1-5-18'''
)) 'qualification operator launcher explicitly permits LocalSystem'
Assert-True ($qualificationLauncherSource.Contains(
    '[System.Security.Principal.WindowsBuiltInRole]::Administrator'
)) 'qualification operator launcher requires administrator-equivalent rights'
Assert-True ($qualificationLauncherSource.Contains(
    '$launchId = [Guid]::NewGuid().ToString(''N'')'
)) 'qualification operator launcher creates a unique task identity'
Assert-True ($qualificationLauncherSource.Contains(
    '-File'', $Setup.qualifier'
)) 'temporary task invokes only the installed qualification harness'
Assert-True ($qualificationLauncherSource.Contains(
    '-Mode'', $QualificationMode'
)) 'temporary task passes the validated closed mode'
Assert-True ($qualificationLauncherSource.Contains(
    '-LogonType Interactive'
)) 'temporary task uses the target interactive token'
Assert-True ($qualificationLauncherSource.Contains(
    '-RunLevel Highest'
)) 'temporary task runs elevated in the target interactive session'
Assert-True (-not ($qualificationLauncherSource.Contains(
    'New-ScheduledTaskTrigger'
))) 'temporary task has no persistent trigger'
Assert-True (-not ($qualificationLauncherSource -match '(?i)-Password\b')) (
    'qualification operator launcher never supplies a task password'
)
Assert-True (-not ($qualificationLauncherSource -match '(?i)-Credential\b')) (
    'qualification operator launcher never accepts a credential object'
)
Assert-True ($qualificationLauncherSource.Contains(
    'function Assert-OwnedTemporaryTask'
)) 'qualification operator launcher fingerprints its temporary task'
Assert-True ($qualificationLauncherSource.Contains(
    '[string]$Task.Description -cne $Description'
)) 'temporary-task ownership includes the unique description'
Assert-True ($qualificationLauncherSource.Contains(
    'Stop-ScheduledTask'
)) 'qualification operator launcher stops its running temporary task'
Assert-True ($qualificationLauncherSource.Contains(
    'Unregister-ScheduledTask'
)) 'qualification operator launcher unregisters its temporary task'
Assert-True ($qualificationLauncherSource.Contains(
    'Remove-OwnedTemporaryTask'
)) 'qualification operator launcher cleans up through ownership validation'
Assert-True ($qualificationLauncherSource.Contains(
    'function Get-AppendedQualificationRecordLine'
)) 'qualification operator launcher reads only bytes appended after launch'
Assert-True ($qualificationLauncherSource.Contains(
    "throw 'qualification_record_count_mismatch'"
)) 'qualification operator launcher requires exactly one appended record'
Assert-True ($qualificationLauncherSource.Contains(
    '$taskResult = [int64]$taskInfo.LastTaskResult'
)) 'qualification operator launcher verifies the scheduled-task result'
Assert-True ($qualificationLauncherSource.Contains(
    'if ($recordValidated -and $null -ne $recordLine)'
)) 'qualification operator launcher emits only a fully validated record'
Assert-True ($qualificationLauncherSource.Contains(
    'Write-Output $recordLine'
)) 'qualification operator launcher emits the exact appended JSON record'
Assert-True (-not ($qualificationLauncherSource.Contains(
    'Write-Host'
))) 'qualification operator launcher has no additional host output'
Assert-True ($qualificationLauncherSource.Contains(
    '$modeTimeoutSeconds = @{'
)) 'qualification operator launcher defines bounded per-mode deadlines'

Write-Host (
    "windows-worker static tests passed ($assertionCount assertions)."
)
