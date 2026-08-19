[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$TaskName = 'Innervision Synth Worker',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$FullscreenTaskName = 'Innervision Synth Fullscreen',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$OldTaskName = 'InnervisionSynth24x7',

    [string]$Root = 'C:\qa\phase0-v3'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Assert-Administrator {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole(
        [System.Security.Principal.WindowsBuiltInRole]::Administrator
    )) {
        throw 'Administrator privileges are required.'
    }
}

function Get-RootTask {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [switch]$Required
    )

    $task = Get-ScheduledTask `
        -TaskPath '\' `
        -TaskName $Name `
        -ErrorAction SilentlyContinue
    if ($Required -and $null -eq $task) {
        throw 'Required legacy scheduled task does not exist.'
    }
    return $task
}

function Stop-AndDisableNewTask {
    param([Parameter(Mandatory = $true)][string]$Name)

    $task = Get-RootTask -Name $Name
    if ($null -eq $task) {
        return
    }
    Disable-ScheduledTask -TaskPath '\' -TaskName $Name | Out-Null
    $task = Get-RootTask -Name $Name -Required
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskPath '\' -TaskName $Name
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

function Stop-CanonicalWorkerProcesses {
    param([Parameter(Mandatory = $true)][string]$InstallRoot)

    $rootText = [System.IO.Path]::GetFullPath($InstallRoot)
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
    }
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows is required.'
}
Assert-Administrator
if (
    $TaskName -cne $TaskName.Trim() -or
    $FullscreenTaskName -cne $FullscreenTaskName.Trim() -or
    $OldTaskName -cne $OldTaskName.Trim()
) {
    throw 'Task names cannot have surrounding whitespace.'
}
$taskNames = @($TaskName, $FullscreenTaskName, $OldTaskName)
for ($left = 0; $left -lt $taskNames.Count; $left += 1) {
    for ($right = $left + 1; $right -lt $taskNames.Count; $right += 1) {
        if ($taskNames[$left].Equals(
            $taskNames[$right],
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw 'Worker, fullscreen, and legacy task names must differ.'
        }
    }
}

$mutex = New-Object System.Threading.Mutex(
    $false,
    'Global\InnervisionPhase0WorkerBootstrap'
)
$mutexAcquired = $false
try {
    try {
        $mutexAcquired = $mutex.WaitOne([TimeSpan]::FromSeconds(30))
    } catch [System.Threading.AbandonedMutexException] {
        $mutexAcquired = $true
    }
    if (-not $mutexAcquired) {
        throw 'Another worker bootstrap or rollback is already running.'
    }

    [void](Get-RootTask -Name $OldTaskName -Required)
    Stop-AndDisableNewTask -Name $FullscreenTaskName
    Stop-AndDisableNewTask -Name $TaskName
    Stop-CanonicalWorkerProcesses -InstallRoot $Root
    Enable-ScheduledTask `
        -TaskPath '\' `
        -TaskName $OldTaskName |
            Out-Null
    Start-ScheduledTask -TaskPath '\' -TaskName $OldTaskName
    # The display-recovery task is intentionally retained for legacy playback.
    # The fullscreen task stays disabled for legacy playback.
    Write-Host 'Legacy worker rollback completed successfully.'
} finally {
    if ($mutexAcquired) {
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
}
