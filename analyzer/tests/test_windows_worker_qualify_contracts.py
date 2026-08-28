"""Textual safety contracts for the Windows qualification harness."""

from __future__ import annotations

import re
from pathlib import Path

SCRIPTS = Path(__file__).parents[2] / "scripts"
SCRIPT = (SCRIPTS / "windows-worker-qualify.ps1").read_text(encoding="utf-8")
LAUNCHER = (SCRIPTS / "windows-worker-qualify-launch.ps1").read_text(encoding="utf-8")
BOOTSTRAP = (SCRIPTS / "windows-worker-bootstrap.ps1").read_text(encoding="utf-8")
ROLLBACK = (SCRIPTS / "windows-worker-rollback.ps1").read_text(encoding="utf-8")
REGISTER = (SCRIPTS / "windows-worker-register.ps1").read_text(encoding="utf-8")
RUN = (SCRIPTS / "windows-worker-run.ps1").read_text(encoding="utf-8")
FULLSCREEN = (SCRIPTS / "windows-synth-fullscreen.ps1").read_text(encoding="utf-8")
WORKER = (Path(__file__).parents[1] / "analyzer" / "worker.py").read_text(encoding="utf-8")


def test_modes_are_an_explicit_closed_validate_set() -> None:
    parameter_block = SCRIPT[: SCRIPT.index("$ErrorActionPreference")]
    for mode in (
        "Snapshot",
        "WorkerCrash",
        "SynthCrash",
        "DesktopCrash",
        "RdpDisconnect",
        "NetworkOutage",
        "DiskPressure",
        "AuthExpiry",
    ):
        assert f"'{mode}'" in parameter_block
    assert "[ValidateSet(" in parameter_block
    assert "[string]$Mode" in parameter_block
    assert "[ValidateRange(1, 60)]" in parameter_block
    assert "[string]$Root" not in parameter_block
    assert "[string]$TaskName" not in parameter_block
    assert "[string]$DesktopExecutable" not in parameter_block


def test_operator_launcher_has_the_same_closed_non_secret_parameter_contract() -> None:
    parameter_block = LAUNCHER[: LAUNCHER.index("$ErrorActionPreference")]
    for mode in (
        "Snapshot",
        "WorkerCrash",
        "SynthCrash",
        "DesktopCrash",
        "RdpDisconnect",
        "NetworkOutage",
        "DiskPressure",
        "AuthExpiry",
    ):
        assert f"'{mode}'" in parameter_block
    assert "[ValidateSet(" in parameter_block
    assert "[string]$Mode" in parameter_block
    assert "[ValidateRange(1, 60)]" in parameter_block
    assert "[int]$NetworkOutageSeconds = 30" in parameter_block
    assert not re.search(
        r"(?i)\[(?:string|securestring|object)\]\$(?:"
        r"argument|argv|credential|password|secret|token)",
        parameter_block,
    )


def test_operator_launcher_validates_setup_paths_identity_and_concurrency() -> None:
    assert "$installRoot = 'C:\\qa\\phase0-v3'" in LAUNCHER
    assert "$setupSchema = 'innervision-phase0-windows-setup/v1'" in LAUNCHER
    assert "function Get-ValidatedSetup" in LAUNCHER
    assert "function Assert-RequiredPath" in LAUNCHER
    assert "function Test-PathContained" in LAUNCHER
    assert "[System.IO.FileAttributes]::ReparsePoint" in LAUNCHER
    assert "'target_user_sid'" in LAUNCHER
    assert "function Get-TranslatedSidValue" in LAUNCHER
    assert "System.Security.Principal.NTAccount" in LAUNCHER
    assert "[System.Security.Principal.SecurityIdentifier]" in LAUNCHER
    assert "Assert-NoSecretPropertyNames -Value $setup" in LAUNCHER
    assert "Global\\InnervisionPhase0QualificationLaunch" in LAUNCHER
    assert "System.Security.Principal.WindowsBuiltInRole]::Administrator" in LAUNCHER
    assert "$identity.User.Value -ceq 'S-1-5-18'" in LAUNCHER


def test_operator_launcher_uses_one_owned_elevated_interactive_task() -> None:
    assert "$launchId = [Guid]::NewGuid().ToString('N')" in LAUNCHER
    assert "$temporaryTaskName = $temporaryTaskPrefix + $launchId" in LAUNCHER
    registration = LAUNCHER[
        LAUNCHER.index("function Register-QualificationTask") :
        LAUNCHER.index("function Remove-OwnedTemporaryTask")
    ]
    assert "New-ScheduledTaskAction" in registration
    assert "-File', $Setup.qualifier" in LAUNCHER
    assert "-Mode', $QualificationMode" in LAUNCHER
    assert "-UserId $Setup.target_user" in registration
    assert "-LogonType Interactive" in registration
    assert "-RunLevel Highest" in registration
    assert "New-ScheduledTaskTrigger" not in registration
    assert "-Force" not in registration
    assert not re.search(r"(?i)-(Password|Credential)\b", registration)
    assert "function Assert-OwnedTemporaryTask" in LAUNCHER
    assert "[string]$Task.Description -cne $Description" in LAUNCHER
    cleanup = LAUNCHER[LAUNCHER.index("function Remove-OwnedTemporaryTask") :]
    assert "Stop-ScheduledTask" in cleanup
    assert "Unregister-ScheduledTask" in cleanup
    assert "-TaskName $TaskName" in cleanup
    assert "-Confirm:$false" in cleanup
    finally_block = LAUNCHER[LAUNCHER.rindex("} finally {") :]
    assert "Remove-OwnedTemporaryTask" in finally_block


def test_operator_launcher_returns_one_new_record_and_checks_task_result() -> None:
    assert "$modeTimeoutSeconds = @{" in LAUNCHER
    for mode in (
        "Snapshot",
        "WorkerCrash",
        "SynthCrash",
        "DesktopCrash",
        "RdpDisconnect",
        "NetworkOutage",
        "DiskPressure",
        "AuthExpiry",
    ):
        assert re.search(rf"(?m)^\s*{mode}\s*=\s*[1-9][0-9]*$", LAUNCHER)
    cursor = LAUNCHER.index("$qualificationOffset = Get-QualificationFileCursor")
    task_start = LAUNCHER.index("Start-ScheduledTask", cursor)
    assert cursor < task_start
    assert "function Get-AppendedQualificationRecordLine" in LAUNCHER
    assert "throw 'qualification_record_count_mismatch'" in LAUNCHER
    assert "$taskResult = [int64]$taskInfo.LastTaskResult" in LAUNCHER
    assert "qualification_record_task_result_mismatch" in LAUNCHER
    assert "$recordValidated = $true" in LAUNCHER
    assert "if ($recordValidated -and $null -ne $recordLine)" in LAUNCHER
    assert "Write-Output $recordLine" in LAUNCHER
    assert LAUNCHER.count("Write-Output $recordLine") == 1
    assert "Write-Host" not in LAUNCHER


def test_worker_launcher_restarts_one_validated_command_with_bounded_backoff() -> None:
    assert "$initialRestartBackoffSeconds = 5" in RUN
    assert "$maximumRestartBackoffSeconds = 60" in RUN
    assert "$restartPollMilliseconds = 250" in RUN
    loop_start = RUN.index("while ($true)")
    for validation in (
        "$resolvedCatalogRoot = Resolve-RequiredDirectory",
        "$launcherRecordPath = Assert-LauncherRecordPath",
        "$resolvedElectronExecutable = Resolve-RequiredFile",
        "$validatedCommand = $resolvedCommand",
        "$validatedWorkingDirectory = $workingDirectory",
        "$validatedArguments = [string[]]$arguments.Clone()",
    ):
        assert RUN.index(validation) < loop_start
    loop = RUN[loop_start:]
    assert "& $validatedCommand @validatedArguments" in loop
    assert "Write-LauncherRestartRecord `" in loop
    assert "Wait-RestartBackoff `" in loop
    assert "$restartBackoffSeconds * 2" in loop
    assert "$maximumRestartBackoffSeconds" in loop
    assert "Test-StopRequested -Path $resolvedStopMarker" in loop
    assert (
        "throw 'Windows worker launcher failed before the worker process started.'"
        in loop
    )
    assert "$exitCode = 1" not in loop
    assert "exit $exitCode" not in RUN
    assert "exit 0" in RUN
    assert "Start-ScheduledTask" not in RUN


def test_worker_launcher_restart_record_is_fsynced_versioned_and_non_secret() -> None:
    assert "$launcherRecordSchema = 'innervision-phase0-windows-launcher/v1'" in RUN
    assert "'launcher.jsonl'" in RUN
    record_writer = RUN[
        RUN.index("function Write-LauncherRestartRecord") :
        RUN.index("function Wait-RestartBackoff")
    ]
    for field in (
        "schema = $launcherRecordSchema",
        "event = 'worker_restart_scheduled'",
        "exit_code = $ExitCode",
        "restart_count = $RestartCount",
        "backoff_seconds = $BackoffSeconds",
    ):
        assert field in record_writer
    assert "[System.IO.FileMode]::Append" in record_writer
    assert "$writer.Flush()" in record_writer
    assert "$stream.Flush($true)" in record_writer
    assert "$arguments" not in record_writer
    assert "$validatedArguments" not in record_writer
    assert "$env:" not in record_writer
    assert "GetEnvironmentVariable" not in record_writer
    assert "Exception" not in record_writer


def test_worker_launcher_backoff_sleep_is_stop_interruptible() -> None:
    wait = RUN[
        RUN.index("function Wait-RestartBackoff") :
        RUN.index("if (-not (Test-FiniteUnitInterval")
    ]
    assert "[ValidateRange(1, 60)]" in wait
    assert "Test-StopRequested -Path $StopPath" in wait
    assert "Start-Sleep -Milliseconds $sleepMilliseconds" in wait
    assert "$restartPollMilliseconds" in wait
    assert "Start-Sleep -Seconds" not in wait


def test_worker_single_instance_remains_owned_by_python_lock() -> None:
    assert 'self.lock_path = self.output_root / ".worker.lock"' in WORKER
    assert "instance_lock = self.dependencies.acquire_instance_lock(self.lock_path)" in WORKER
    assert 'raise WorkerError("worker_already_running")' in WORKER
    assert "instance_lock.release()" in WORKER
    assert "System.Threading.Mutex" not in RUN
    assert "-MultipleInstances IgnoreNew" in REGISTER
    assert "-MultipleInstances IgnoreNew" in BOOTSTRAP


def test_faults_resolve_only_qualified_setup_task_and_process_contracts() -> None:
    assert "$installRoot = 'C:\\qa\\phase0-v3'" in SCRIPT
    assert "$setupSchema = 'innervision-phase0-windows-setup/v1'" in SCRIPT
    assert "Global\\InnervisionPhase0WorkerBootstrap" in SCRIPT
    assert "function Get-QualifiedSetup" in SCRIPT
    assert "function Get-ExpectedTaskArguments" in SCRIPT
    assert "function Get-QualifiedTask" in SCRIPT
    assert "function Get-LatestValidHeartbeat" in SCRIPT
    assert "function Get-HeartbeatRoleProcess" in SCRIPT
    assert "function Get-ExactPathProcess" in SCRIPT
    assert "Get-ExactRoleProcess" in SCRIPT
    assert "Get-Process -Id $ProcessId" in SCRIPT
    assert "$executablePath = [string]$process.Path" in SCRIPT
    assert "$processSessionId = [int]$process.SessionId" in SCRIPT
    assert "[string]::IsNullOrWhiteSpace($executablePath)" in SCRIPT
    assert "'Worker' { [string]$Setup.venv_python }" in SCRIPT
    assert "'Synth' { [string]$Setup.electron_executable }" in SCRIPT
    assert "'Desktop' { [string]$Setup.desktop_executable }" in SCRIPT
    assert "Stop-Process -Id $ProcessId -Force" in SCRIPT
    assert "Stop-ScheduledTask" not in SCRIPT
    assert "taskkill" not in SCRIPT.lower()
    assert "Get-CimInstance" not in SCRIPT
    assert "Win32_Process" not in SCRIPT
    assert "CommandLine" not in SCRIPT
    assert not re.search(r"(?i)Get-Process\s+-(Name|ProcessName)", SCRIPT)


def test_process_snapshots_and_faults_use_fresh_worker_heartbeat_pids() -> None:
    snapshot = SCRIPT[
        SCRIPT.index("function Get-ProcessSnapshot") :
        SCRIPT.index("function Get-OptionalProperty")
    ]
    assert "Get-LatestValidHeartbeat" in snapshot
    assert "Test-HeartbeatFresh" in snapshot
    assert "Get-HeartbeatRoleProcess" in snapshot
    for role in ("Worker", "Synth", "Desktop"):
        assert f"'{role}'" in snapshot

    heartbeat_ids = SCRIPT[
        SCRIPT.index("function Get-HeartbeatProcessId") :
        SCRIPT.index("function Get-ProcessSnapshot")
    ]
    for property_name in (
        "worker_process_id",
        "synth_process_id",
        "desktop_process_id",
    ):
        assert f"'{property_name}'" in heartbeat_ids

    target = SCRIPT[
        SCRIPT.index("function Wait-ForFaultTarget") :
        SCRIPT.index("function Stop-ExactRoleProcess")
    ]
    assert "$faultTargetTimeoutSeconds = 119" in SCRIPT
    assert "Get-LatestValidHeartbeat" in target
    assert "Test-HeartbeatFresh" in target
    assert "'attempt_running'" in target
    assert "Start-Sleep -Milliseconds 500" in target

    stop = SCRIPT[
        SCRIPT.index("function Stop-ExactRoleProcess") :
        SCRIPT.index("function Wait-ForCrashRecovery")
    ]
    assert stop.index("Get-LatestValidHeartbeat") < stop.index("Stop-Process")
    assert "Test-HeartbeatFresh" in stop
    assert "[int]$publishedProcessId -ne $ProcessId" in stop
    assert "Get-HeartbeatRoleProcess" in stop


def test_crash_recovery_requires_post_fault_pid_change_and_exact_role() -> None:
    recovery = SCRIPT[
        SCRIPT.index("function Wait-ForCrashRecovery") :
        SCRIPT.index("function Test-NewDesktopCaptureEvidence")
    ]
    assert "$heartbeatAt -gt $FaultAtUtc" in recovery
    assert "[int]$newId -ne $KilledProcessId" in recovery
    assert "Get-HeartbeatRoleProcess" in recovery
    assert "'attempt_running'" in recovery
    assert "if ($seconds -ge 120)" in recovery
    assert "Start-ScheduledTask" not in recovery
    assert "Start-QualifiedWorkerTaskIfNeeded" not in SCRIPT


def test_pre_snapshot_failure_stages_remain_granular() -> None:
    pre_snapshot = SCRIPT[
        SCRIPT.index("$failureReason = 'setup_record_validation_failed'") :
        SCRIPT.index("switch ($Mode)")
    ]
    stages = (
        "setup_record_validation_failed",
        "worker_task_validation_failed",
        "display_task_validation_failed",
        "interactive_session_validation_failed",
        "worker_task_snapshot_failed",
        "display_task_snapshot_failed",
        "process_snapshot_failed",
        "display_session_snapshot_failed",
        "upload_snapshot_failed",
    )
    positions = [pre_snapshot.index(f"'{stage}'") for stage in stages]
    assert positions == sorted(positions)


def test_crash_recovery_is_strictly_below_two_minutes_and_wrapper_owned() -> None:
    assert "$recoveryTimeoutSeconds = 119" in SCRIPT
    assert "if ($seconds -ge 120)" in SCRIPT
    assert "Wait-ForCrashRecovery" in SCRIPT
    crash_dispatch = SCRIPT[
        SCRIPT.index("{ $_ -in @('WorkerCrash'") : SCRIPT.index("'RdpDisconnect' {")
    ]
    assert "finally {" in crash_dispatch
    assert "Wait-ForCrashRecovery" in crash_dispatch
    assert "Start-ScheduledTask" not in crash_dispatch
    assert "Start-QualifiedWorkerTaskIfNeeded" not in crash_dispatch


def test_bootstrap_registers_display_before_delayed_worker_and_records_contract() -> None:
    parameter_block = BOOTSTRAP[: BOOTSTRAP.index("$ErrorActionPreference")]
    assert "[string]$DisplayRecoveryTaskName = 'Innervision Display Recovery'" in parameter_block
    assert "[string]$FullscreenTaskName = 'Innervision Synth Fullscreen'" in parameter_block
    assert "[int]$FullscreenCropBottomPixels = 200" in parameter_block
    assert "$workerTriggerDelaySeconds = 30" in BOOTSTRAP
    display_registration = BOOTSTRAP[
        BOOTSTRAP.index("function Register-DisplayRecoveryTask") :
        BOOTSTRAP.index("function Register-WorkerTask")
    ]
    assert "New-ScheduledTaskAction" in display_registration
    assert "-Execute $DisplaySwitchExecutable" in display_registration
    assert "-Argument '/external'" in display_registration
    assert "New-ScheduledTaskTrigger -AtLogOn -User $UserName" in display_registration
    assert "-UserId $UserName" in display_registration
    assert "-LogonType Interactive" in display_registration
    assert "-RunLevel Limited" in display_registration
    fullscreen_registration = BOOTSTRAP[
        BOOTSTRAP.index("function Register-FullscreenTask") :
        BOOTSTRAP.index("function Register-WorkerTask")
    ]
    assert "'-ElectronExecutable', $ElectronPath" in fullscreen_registration
    assert "'-VisibleWidth', '1920'" in fullscreen_registration
    assert "'-VisibleHeight', '1080'" in fullscreen_registration
    assert "'-CropBottomPixels', ([string]$CropBottomPixels)" in fullscreen_registration
    assert (
        "$logonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $UserName"
        in fullscreen_registration
    )
    assert "$logonTrigger.Delay = 'PT10S'" in fullscreen_registration
    assert "-RepetitionInterval (New-TimeSpan -Minutes 1)" in fullscreen_registration
    assert "-RepetitionDuration (New-TimeSpan -Days 3650)" in fullscreen_registration
    assert "-Trigger @($logonTrigger, $recoveryTrigger)" in fullscreen_registration
    assert "-LogonType Interactive" in fullscreen_registration
    assert "-RunLevel Limited" in fullscreen_registration
    worker_registration = BOOTSTRAP[
        BOOTSTRAP.index("function Register-WorkerTask") :
        BOOTSTRAP.index("function Start-AndVerifyDisplayRecoveryTask")
    ]
    assert "$trigger.Delay = 'PT30S'" in worker_registration
    display_call = BOOTSTRAP.index("Register-DisplayRecoveryTask `")
    display_start = BOOTSTRAP.index("Start-AndVerifyDisplayRecoveryTask", display_call)
    fullscreen_call = BOOTSTRAP.index("Register-FullscreenTask `", display_start)
    fullscreen_start = BOOTSTRAP.index("Start-AndVerifyFullscreenTask", fullscreen_call)
    worker_call = BOOTSTRAP.index("Register-WorkerTask `", fullscreen_start)
    worker_start = BOOTSTRAP.index("Start-AndVerifyWorkerTask", worker_call)
    assert (
        display_call
        < display_start
        < fullscreen_call
        < fullscreen_start
        < worker_call
        < worker_start
    )
    assert "Start-Sleep -Seconds $workerTriggerDelaySeconds" in BOOTSTRAP[
        worker_call:worker_start
    ]
    assert "display_recovery_task_name = $DisplayRecoveryTaskName" in BOOTSTRAP
    assert "fullscreen_task_name = $FullscreenTaskName" in BOOTSTRAP
    assert "fullscreen_crop_bottom_pixels = $FullscreenCropBottomPixels" in BOOTSTRAP
    assert "worker_trigger_delay_seconds = $workerTriggerDelaySeconds" in BOOTSTRAP
    assert "'windows-synth-fullscreen.ps1'" in BOOTSTRAP
    assert "'windows-worker-qualify-launch.ps1'" in BOOTSTRAP
    assert (
        "(Join-Path $repositoryRoot 'scripts\\windows-worker-qualify-launch.ps1')"
        in BOOTSTRAP
    )


def test_fullscreen_watcher_is_exact_process_and_session_scoped() -> None:
    parameter_block = FULLSCREEN[: FULLSCREEN.index("$ErrorActionPreference")]
    for name in (
        "ElectronExecutable",
        "ProcessMarker",
        "VisibleWidth",
        "VisibleHeight",
        "CropBottomPixels",
        "PollMilliseconds",
        "LogPath",
    ):
        assert f"${name}" in parameter_block
    assert "-Filter \"Name = 'electron.exe'\"" in FULLSCREEN
    assert "$_.ExecutablePath.Equals(" in FULLSCREEN
    assert "[int]$_.SessionId -eq $sessionId" in FULLSCREEN
    assert "[ValidateSet('synth-worker', 'synth-rotator')]" in FULLSCREEN
    assert "[regex]::Escape($ProcessMarker)" in FULLSCREEN
    assert "-match $processMarkerPattern" in FULLSCREEN
    assert "$firstApplication = -not $applied.ContainsKey($candidateId)" in FULLSCREEN
    assert "::SetMenu(" in FULLSCREEN
    assert "$windowHeight = $VisibleHeight + $CropBottomPixels" in FULLSCREEN
    assert "GetWindowRect" in FULLSCREEN
    assert "$rectangle.Left -ne 0" in FULLSCREEN
    assert "window_update_failed" in FULLSCREEN
    assert "$candidate.CommandLine" not in FULLSCREEN


def test_qualification_validates_exact_worker_and_display_tasks() -> None:
    assert "$workerTriggerDelaySeconds = 30" in SCRIPT
    assert "$workerTriggerDelayIso8601 = 'PT30S'" in SCRIPT
    assert "-Name 'display_recovery_task_name'" in SCRIPT
    assert "-Name 'worker_trigger_delay_seconds'" in SCRIPT
    assert "-Name 'target_user_sid'" in SCRIPT
    assert "function Get-TranslatedSidValue" in SCRIPT
    assert "function Test-IdentitySidEqual" in SCRIPT
    worker_task = SCRIPT[
        SCRIPT.index("function Get-QualifiedTask") :
        SCRIPT.index("function Get-QualifiedDisplayRecoveryTask")
    ]
    assert "-ExpectedSid $Setup.target_user_sid" in worker_task
    assert "$Setup.target_user," not in worker_task
    assert "[string]$triggers[0].Delay -cne $workerTriggerDelayIso8601" in worker_task
    display_task = SCRIPT[
        SCRIPT.index("function Get-QualifiedDisplayRecoveryTask") :
        SCRIPT.index("function ConvertTo-UtcString")
    ]
    assert "-ExpectedSid $Setup.target_user_sid" in display_task
    assert "$Setup.target_user," not in display_task
    assert "System32\\DisplaySwitch.exe" in display_task
    assert "[string]$actions[0].Arguments -cne '/external'" in display_task
    assert "[string]$task.Principal.LogonType -cne 'Interactive'" in display_task
    assert "[string]$task.Principal.RunLevel -cne 'Limited'" in display_task


def test_rdp_disconnect_transfers_to_console_before_requalifying_continuity() -> None:
    assert "System32\\tscon.exe" in SCRIPT
    assert "'/dest:console'" in SCRIPT
    assert "System32\\tsdiscon.exe" not in SCRIPT
    rdp_block = SCRIPT[
        SCRIPT.index("'RdpDisconnect' {") : SCRIPT.index("'NetworkOutage' {")
    ]
    transfer = rdp_block.index("$null = & $tscon")
    console_wait = rdp_block.index("Wait-ForConsoleSessionTransfer")
    display_recovery = rdp_block.index("Invoke-DisplayRecoveryTask")
    preflight = rdp_block.index("Wait-ForInteractive1920x1080Preflight")
    continuity = rdp_block.index("Wait-ForContinuity")
    assert transfer < console_wait < display_recovery < preflight < continuity
    assert "-AfterUtc $continuityAfterUtc" in rdp_block
    assert "-DeadlineUtc $deadlineUtc" in rdp_block
    assert "-RequireCapture" in rdp_block
    assert "-RequireDesktop" in rdp_block
    assert "$qualifiedDisplayWidth = 1920" in SCRIPT
    assert "$qualifiedDisplayHeight = 1080" in SCRIPT
    assert "[int]$Snapshot.monitor_count -eq 1" in SCRIPT
    assert "[int]$Snapshot.active_console_session_id -eq $SessionId" in SCRIPT
    assert "from analyzer.preflight import probe_gui_display" in SCRIPT
    assert "r=probe_gui_display(1920, 1080)" in SCRIPT
    assert "function Test-NewDesktopCaptureEvidence" in SCRIPT
    assert "Innervision Desktop\\innervision-capture\\recordings" in SCRIPT
    assert "heartbeat_capture_continuity_failed" in SCRIPT
    assert not re.search(r"(?i)(?:^|[\\\s])logoff(?:\.exe)?(?:\s|$)", SCRIPT)
    assert "shutdown.exe" not in SCRIPT.lower()


def test_usbmmidd_reduction_is_diagnostic_only_and_rollback_retains_display_task() -> None:
    assert "function Get-UsbmmiddDiagnosticRecommendation" in SCRIPT
    assert "deviceinstaller64.exe enableidd 0 manually" in SCRIPT
    assert "unknown or physical display" in SCRIPT
    assert not re.search(r"(?im)^\s*(?:&|Start-Process)\s+.*deviceinstaller", SCRIPT)
    for startup_script in (BOOTSTRAP, ROLLBACK, REGISTER, RUN):
        assert "enableidd 0" not in startup_script
        assert "deviceinstaller64" not in startup_script
    assert "display-recovery task is intentionally retained for legacy playback" in ROLLBACK
    assert "Unregister-ScheduledTask" not in ROLLBACK


def test_network_fault_is_short_desktop_only_and_always_removed() -> None:
    network_block = SCRIPT[
        SCRIPT.index("'NetworkOutage' {") : SCRIPT.index("'DiskPressure' {")
    ]
    assert "$firewallPolicyStore = 'PersistentStore'" in SCRIPT
    assert "-PolicyStore ActiveStore" in SCRIPT
    assert "-Direction Outbound" in network_block
    assert "-Action Block" in network_block
    assert "-Program $setup.desktop_executable" in network_block
    assert "Start-Sleep -Seconds $NetworkOutageSeconds" in network_block
    assert "finally {" in network_block
    assert "Remove-NetFirewallRule" in network_block
    assert "Disable-NetAdapter" not in SCRIPT
    assert "Set-NetFirewallProfile" not in SCRIPT


def test_disk_pressure_uses_production_retention_on_tiny_isolated_tree() -> None:
    assert "from analyzer.worker import prune_output_retention" in SCRIPT
    assert "'retention-' + [Guid]::NewGuid().ToString('N')" in SCRIPT
    assert "(New-Object byte[] 2048)" in SCRIPT
    assert "bytes_created = 4096" in SCRIPT
    assert "max_bytes=1024" in SCRIPT
    assert "Remove-Item -LiteralPath $testRoot -Recurse -Force" in SCRIPT
    assert "fsutil" not in SCRIPT.lower()


def test_auth_expiry_uses_empty_synthetic_environment_without_network() -> None:
    assert '"https://qualification.invalid/auth"' in SCRIPT
    assert '"INNERVISION_QUALIFICATION_ABSENT_TOKEN"' in SCRIPT
    assert "environ={}" in SCRIPT
    assert '"http_status" not in result.details' in SCRIPT
    assert "live_auth_material_used = $false" in SCRIPT
    assert "network_request_attempted = $false" in SCRIPT
    assert not re.search(
        r"(?i)\[(?:string|securestring)\]\$(?:token|password|secret|credential)",
        SCRIPT,
    )


def test_qualification_record_is_versioned_non_secret_and_append_only() -> None:
    assert (
        "$qualificationSchema = 'innervision-phase0-windows-qualification/v1'"
        in SCRIPT
    )
    assert "'qualification.jsonl'" in SCRIPT
    assert "[System.IO.FileMode]::Append" in SCRIPT
    assert "before = $before" in SCRIPT
    assert "after = $after" in SCRIPT
    assert "deltas = $deltas" in SCRIPT
    assert "failure_detail = $failureDetail" in SCRIPT
    assert "function ConvertTo-SanitizedInternalFailureDetail" in SCRIPT
    assert "return 'external_operation_failed'" in SCRIPT
    assert '"Qualification failed: $failureReason ($failureDetail)"' in SCRIPT
    assert "failed_uploads = Get-FailedUploadSnapshot" in SCRIPT
    assert "CommandLine =" not in SCRIPT
    assert "GetEnvironmentVariables" not in SCRIPT
