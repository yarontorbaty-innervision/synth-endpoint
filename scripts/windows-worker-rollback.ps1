[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$TaskName = 'Innervision Synth Worker',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{0,127}$')]
    [string]$OldTaskName = 'InnervisionSynth24x7'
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
            throw 'New worker task did not stop in time.'
        }
    }
}

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows is required.'
}
Assert-Administrator
if (
    $TaskName -cne $TaskName.Trim() -or
    $OldTaskName -cne $OldTaskName.Trim()
) {
    throw 'Task names cannot have surrounding whitespace.'
}
if ($TaskName.Equals(
    $OldTaskName,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw 'New and old scheduled task names must differ.'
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
    Stop-AndDisableNewTask -Name $TaskName
    Enable-ScheduledTask `
        -TaskPath '\' `
        -TaskName $OldTaskName |
            Out-Null
    Start-ScheduledTask -TaskPath '\' -TaskName $OldTaskName
    Write-Host 'Legacy worker rollback completed successfully.'
} finally {
    if ($mutexAcquired) {
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
}
