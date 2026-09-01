[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$GitHubToken,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{40}$")]
    [string]$Revision,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$ControlSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$ControlUiSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$RunnerSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$DesktopSha256,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9a-f]{64}$")]
    [string]$DesktopControlScriptSha256,

    [string]$ConfigPath = "C:\qa\phase0-v3\fixture-control\control.json",
    [string]$SourceRoot = "C:\qa\phase0-v3\current\source\analyzer\analyzer\fixtures",
    [string]$DesktopExecutable = "C:\Users\qaadmin\AppData\Local\InnervisionDesktop\app-0.3.7\Innervision Desktop.exe",
    [string]$DesktopRecordingsRoot = "C:\Users\qaadmin\AppData\Roaming\Innervision Desktop\innervision-capture\recordings",
    [string]$InteractiveUser = "$env:COMPUTERNAME\qaadmin",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$ControlTaskName = "Innervision Fixture Control",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$StartRecordingTaskName = "Innervision Desktop Recording Start",

    [ValidatePattern("^[A-Za-z0-9 _.-]{1,128}$")]
    [string]$StopRecordingTaskName = "Innervision Desktop Recording Stop"
)

$ErrorActionPreference = "Stop"
$desktopDirectory = Split-Path -Parent $DesktopExecutable
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$deployRoot = "C:\qa\phase0-v3\fixture-control\deploy-$($Revision.Substring(0, 8))"
$backupRoot = "C:\qa\phase0-v3\backups\worker-$($Revision.Substring(0, 8))-$stamp"
$dashboardStopped = $false

try {
    New-Item -ItemType Directory -Force -Path $backupRoot,$deployRoot | Out-Null
    Copy-Item -LiteralPath $ConfigPath -Destination (Join-Path $backupRoot "control.json") -Force
    Copy-Item -LiteralPath (Join-Path $SourceRoot "control.py") -Destination (Join-Path $backupRoot "control.py") -Force
    Copy-Item -LiteralPath (Join-Path $SourceRoot "control_ui.py") -Destination (Join-Path $backupRoot "control_ui.py") -Force
    Copy-Item -LiteralPath (Join-Path $SourceRoot "runner.py") -Destination (Join-Path $backupRoot "runner.py") -Force
    Export-ScheduledTask -TaskName $ControlTaskName |
        Set-Content -LiteralPath (Join-Path $backupRoot "fixture-control.xml") -Encoding UTF8

    $headers = @{
        Authorization = "Bearer $GitHubToken"
        Accept = "application/vnd.github.raw+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent" = "innervision-fixture-control-deployment"
    }
    $controlUri = "https://api.github.com/repos/InnervisionHQ/synth-endpoint/contents/analyzer/analyzer/fixtures/control.py?ref=$Revision"
    $controlUiUri = "https://api.github.com/repos/InnervisionHQ/synth-endpoint/contents/analyzer/analyzer/fixtures/control_ui.py?ref=$Revision"
    $runnerUri = "https://api.github.com/repos/InnervisionHQ/synth-endpoint/contents/analyzer/analyzer/fixtures/runner.py?ref=$Revision"
    $desktopControlUri = "https://api.github.com/repos/InnervisionHQ/synth-endpoint/contents/scripts/windows-desktop-recording-control.ps1?ref=$Revision"
    $stagedControl = Join-Path $deployRoot "control.py"
    $stagedControlUi = Join-Path $deployRoot "control_ui.py"
    $stagedRunner = Join-Path $deployRoot "runner.py"
    $stagedDesktopControl = Join-Path $deployRoot "windows-desktop-recording-control.ps1"
    Invoke-WebRequest -Uri $controlUri -Headers $headers -OutFile $stagedControl -UseBasicParsing
    Invoke-WebRequest -Uri $controlUiUri -Headers $headers -OutFile $stagedControlUi -UseBasicParsing
    Invoke-WebRequest -Uri $runnerUri -Headers $headers -OutFile $stagedRunner -UseBasicParsing
    Invoke-WebRequest -Uri $desktopControlUri -Headers $headers -OutFile $stagedDesktopControl -UseBasicParsing

    $controlHash = (Get-FileHash -LiteralPath $stagedControl -Algorithm SHA256).Hash.ToLowerInvariant()
    $controlUiHash = (Get-FileHash -LiteralPath $stagedControlUi -Algorithm SHA256).Hash.ToLowerInvariant()
    $runnerHash = (Get-FileHash -LiteralPath $stagedRunner -Algorithm SHA256).Hash.ToLowerInvariant()
    $desktopControlHash = (Get-FileHash -LiteralPath $stagedDesktopControl -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($controlHash -ne $ControlSha256) {
        throw "Staged control.py SHA256 mismatch"
    }
    if ($controlUiHash -ne $ControlUiSha256) {
        throw "Staged control_ui.py SHA256 mismatch"
    }
    if ($runnerHash -ne $RunnerSha256) {
        throw "Staged runner.py SHA256 mismatch"
    }
    if ($desktopControlHash -ne $DesktopControlScriptSha256) {
        throw "Staged Desktop recording control script SHA256 mismatch"
    }
    if ((Get-FileHash -LiteralPath $DesktopExecutable -Algorithm SHA256).Hash.ToLowerInvariant() -ne $DesktopSha256) {
        throw "Desktop executable SHA256 mismatch"
    }

    $principal = New-ScheduledTaskPrincipal `
        -UserId $InteractiveUser `
        -LogonType Interactive `
        -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 2) `
        -MultipleInstances IgnoreNew
    $startAction = New-ScheduledTaskAction `
        -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Argument "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$stagedDesktopControl`" -Action Start -DesktopExecutable `"$DesktopExecutable`"" `
        -WorkingDirectory $desktopDirectory
    $stopAction = New-ScheduledTaskAction `
        -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Argument "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$stagedDesktopControl`" -Action Stop -DesktopExecutable `"$DesktopExecutable`"" `
        -WorkingDirectory $desktopDirectory
    Register-ScheduledTask `
        -TaskName $StartRecordingTaskName `
        -Action $startAction `
        -Principal $principal `
        -Settings $settings `
        -Description "Fixed interactive-session Desktop Agent start-recording action for Synth Endpoint." `
        -Force | Out-Null
    Register-ScheduledTask `
        -TaskName $StopRecordingTaskName `
        -Action $stopAction `
        -Principal $principal `
        -Settings $settings `
        -Description "Fixed interactive-session Desktop Agent stop-recording action for Synth Endpoint." `
        -Force | Out-Null

    Copy-Item -LiteralPath $stagedControl -Destination (Join-Path $SourceRoot "control.py") -Force
    Copy-Item -LiteralPath $stagedControlUi -Destination (Join-Path $SourceRoot "control_ui.py") -Force
    Copy-Item -LiteralPath $stagedRunner -Destination (Join-Path $SourceRoot "runner.py") -Force
    $config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
    $config.desktop_executable = $DesktopExecutable
    $config.agent_version = "0.3.7"
    $config.code_revision = $Revision.Substring(0, 8)
    $config | Add-Member -NotePropertyName desktop_recordings_root -NotePropertyValue $DesktopRecordingsRoot -Force
    $config | Add-Member -NotePropertyName desktop_recording_start_task_name -NotePropertyValue $StartRecordingTaskName -Force
    $config | Add-Member -NotePropertyName desktop_recording_stop_task_name -NotePropertyValue $StopRecordingTaskName -Force
    $configTemp = "$ConfigPath.$($Revision.Substring(0, 8)).tmp"
    $json = $config | ConvertTo-Json -Depth 20
    [IO.File]::WriteAllText($configTemp, $json, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $configTemp -Destination $ConfigPath -Force

    Stop-ScheduledTask -TaskName $ControlTaskName -ErrorAction SilentlyContinue
    $dashboardStopped = $true
    Start-Sleep -Seconds 3
    $controlProcesses = @(
        Get-CimInstance Win32_Process |
            Where-Object {
                $_.Name -in @("python.exe", "powershell.exe") -and
                $_.CommandLine -match "analyzer\.fixtures\.control|windows-fixture-control-run\.ps1"
            }
    )
    foreach ($process in $controlProcesses) {
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
    $deadline = (Get-Date).AddSeconds(30)
    do {
        $listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
        if (-not $listener) { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    if ($listener) {
        throw "Dashboard port 8765 did not become free"
    }

    $existingControlTask = Get-ScheduledTask -TaskName $ControlTaskName
    $existingControlAction = $existingControlTask.Actions[0]
    $controlAction = New-ScheduledTaskAction `
        -Execute $existingControlAction.Execute `
        -Argument $existingControlAction.Arguments `
        -WorkingDirectory $existingControlAction.WorkingDirectory
    $controlTrigger = New-ScheduledTaskTrigger -AtLogOn -User $InteractiveUser
    $controlPrincipal = New-ScheduledTaskPrincipal `
        -UserId $InteractiveUser `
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
    Register-ScheduledTask `
        -TaskName $ControlTaskName `
        -Action $controlAction `
        -Trigger $controlTrigger `
        -Principal $controlPrincipal `
        -Settings $controlSettings `
        -Description "Loopback-only workflow fixture operator control plane." `
        -Force | Out-Null

    Start-ScheduledTask -TaskName $ControlTaskName
    $dashboardStopped = $false
    $healthDeadline = (Get-Date).AddSeconds(45)
    do {
        Start-Sleep -Seconds 1
        try {
            $health = Invoke-WebRequest `
                -Uri "http://127.0.0.1:8765/healthz" `
                -UseBasicParsing `
                -TimeoutSec 3
        } catch {
            $health = $null
        }
    } while ((-not $health -or $health.StatusCode -ne 200) -and (Get-Date) -lt $healthDeadline)
    if (-not $health -or $health.StatusCode -ne 200) {
        throw "Dashboard health check failed after deployment"
    }

    $startTask = Get-ScheduledTask -TaskName $StartRecordingTaskName
    $stopTask = Get-ScheduledTask -TaskName $StopRecordingTaskName
    [pscustomobject]@{
        deployed = $true
        backup = $backupRoot
        control_sha256 = $controlHash
        control_ui_sha256 = $controlUiHash
        runner_sha256 = $runnerHash
        desktop_control_sha256 = $desktopControlHash
        health = $health.StatusCode
        control_task = (Get-ScheduledTask -TaskName $ControlTaskName).State.ToString()
        control_task_logon = (
            Get-ScheduledTask -TaskName $ControlTaskName
        ).Principal.LogonType.ToString()
        start_task_principal = $startTask.Principal.UserId
        start_task_logon = $startTask.Principal.LogonType.ToString()
        stop_task_principal = $stopTask.Principal.UserId
        stop_task_logon = $stopTask.Principal.LogonType.ToString()
        regular_task = (Get-ScheduledTask -TaskName "InnervisionSynth24x7").State.ToString()
        fullscreen_task = (Get-ScheduledTask -TaskName "Innervision Synth Fullscreen").State.ToString()
    } | ConvertTo-Json -Compress
} finally {
    Remove-Variable -Name GitHubToken -Force -ErrorAction SilentlyContinue
    if ($dashboardStopped) {
        Start-ScheduledTask -TaskName $ControlTaskName -ErrorAction SilentlyContinue
    }
}
