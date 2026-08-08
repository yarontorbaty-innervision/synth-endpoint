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
    $rollback.ParameterNames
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
Assert-True ($launcherSource.Contains('& $resolvedCommand @arguments')) (
    'launcher invokes the validated command with an argument array'
)
Assert-True ($launcherSource.Contains('$LASTEXITCODE')) (
    'launcher captures the worker process exit status'
)
Assert-True ($launcherSource.Contains('exit $exitCode')) (
    'launcher propagates the worker process exit status'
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
    'ZIP archive contains a symbolic link.',
    'ZIP archive contains duplicate ZIP paths.',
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
Assert-True (-not ($bootstrapSource -match (
    '(?im)^\s*(source|catalog)_archive_path\s*='
))) 'setup JSON excludes local archive paths'

$rollbackSource = $rollback.Source
foreach ($name in @('TaskName', 'OldTaskName', 'Root')) {
    Assert-True ($rollback.ParameterNames -contains $name) (
        "rollback parameter $name exists"
    )
}
Assert-True ($rollbackSource.Contains(
    'Stop-AndDisableNewTask -Name $TaskName'
)) 'rollback stops and disables the new worker task'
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

Write-Host (
    "windows-worker static tests passed ($assertionCount assertions)."
)
