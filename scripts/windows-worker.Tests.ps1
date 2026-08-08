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
foreach ($name in ($launcher.ParameterNames + $register.ParameterNames)) {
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

Write-Host (
    "windows-worker static tests passed ($assertionCount assertions)."
)
