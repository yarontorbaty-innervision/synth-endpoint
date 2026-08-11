# Synth Endpoint Scripts

Quick-start scripts for common operations.

## Scripts

### `run-synth.sh` - Start Synth Endpoint Studio

The main control panel for generating and managing synthetic endpoints.

```bash
# Start the studio
./scripts/run-synth.sh

# Build for distribution
./scripts/run-synth.sh --build

# Clean reinstall
./scripts/run-synth.sh --clean
```

### `generate-app.sh` - Generate App from Workflow/Prompt

Create standalone Electron apps directly from the command line.

```bash
# From existing workflow JSON
./scripts/generate-app.sh -w examples/sample-workflow.json -o ./my-app

# From text prompt (uses LLM)
./scripts/generate-app.sh -p "Login and payment workflow" -o ./login-app

# With custom style
./scripts/generate-app.sh -p "Order system" -s sap -o ./sap-app
./scripts/generate-app.sh -p "Retro terminal" -s dos -o ./dos-app
./scripts/generate-app.sh -p "Classic Windows" -s win95 -o ./win-app

# With Gemini API for better generation
GEMINI_API_KEY=... ./scripts/generate-app.sh -p "CRM workflow" --llm-structure -o ./crm
```

Gemini credentials are read only from `GEMINI_API_KEY`; the script rejects credential-valued arguments.

## Self-Healing Catalog Worker

`innervision-analyze worker run` remains the public Python entry point. On Windows, `windows-worker-run.ps1` is the canonical supervising launcher used by operators and Task Scheduler. It validates the executable, catalog, manifest, output, STOP, and launcher-record paths once; pins `stage`, deterministic playback, seed `1`, and recent-history `12`; then reuses that immutable command snapshot without printing or persisting the argument vector. When Python exits for any reason and STOP is absent, the launcher appends a fsynced `launcher.jsonl` record using schema `innervision-phase0-windows-launcher/v1`, waits with STOP-interruptible exponential backoff of 5, 10, 20, 40, then at most 60 seconds, and relaunches. A present STOP marker exits the launcher cleanly.

```powershell
.\scripts\windows-worker-run.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ManifestPath C:\qa\synth-catalog\manifest.json `
  -StopMarker C:\qa\rotator-output\STOP `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

The launcher resolves `innervision-analyze` by default. For an unpackaged source deployment, pass both `-PythonExecutable C:\qa\venv\Scripts\python.exe` and `-AnalyzerSourceRoot C:\qa\synth-endpoint\analyzer`; it then runs `python -m analyzer.cli worker run`. Omitting the CLI's `--max-rotations` keeps the scheduled worker running until the configured STOP marker appears. State streams to `state.jsonl`, `heartbeat.jsonl`, `outcomes.jsonl`, and `cost.jsonl`; launcher restarts stream only timestamp, exit code, restart count, and backoff to `launcher.jsonl`. Every heartbeat includes the Python worker PID alongside Synth/Desktop PID and liveness telemetry, including idle and cooldown records. `checkpoint.json` restores rotation history, failure counts, and quarantine deadlines after restart. The Python worker's crash-released `.worker.lock` remains the single-instance authority for direct or overlapping launch attempts.

Verified playback adds `-PlaybackMode verified -GeminiModel MODEL` and passes `-VerifySampleRate` explicitly; the default is `0.10`, and explicit `0..1` overrides are preserved. Deterministic playback accepts and ignores the `0.10` default without requiring Gemini. The legacy `windows-synth-24x7.ps1` launcher uses the same sample-rate contract. Optional target authentication adds `-TargetAuthUrl URL`; `-TargetAuthEnvironmentVariable` names the inherited variable and must not reuse a provider credential name such as `GEMINI_API_KEY` or `OPENAI_API_KEY`, or a child-runtime name such as `PATH` or `PYTHONUTF8`. `GEMINI_API_KEY` and the target bearer value must already exist in the launcher's process environment. Neither launcher accepts a credential value, writes an argv transcript, or adds a credential to the scheduled-task action.

Register the persistent task from the intended logged-in account:

```powershell
.\scripts\windows-worker-register.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

The task runs at that user's logon with the ScheduledTasks `Interactive` logon type (`TASK_LOGON_INTERACTIVE_TOKEN`), limited privileges, `IgnoreNew` multiple-instance behavior, one-minute restart intervals, and no execution time limit. The launcher handles Python exits; Task Scheduler remains the outer recovery layer if the PowerShell launcher itself terminates. The task never accepts or stores a password. Provision any required user-scoped environment credentials before the target logon.

### Azure or local archive deployment

`windows-worker-bootstrap.ps1` is the production cutover path for a Windows VM that already has Python 3.12, Electron, Innervision Desktop, the local interactive user, and the legacy `InnervisionSynth24x7` task. It accepts only local source and catalog ZIP paths. Azure Custom Script Extension should download the two archives and the bootstrap script first, then invoke the script with those local filenames. Keep private download URLs in the extension's protected settings or use managed identity; never put a SAS value in `commandToExecute`.

Publish the expected SHA-256 values through a trusted channel. Do not calculate the "expected" values from the files after they arrive on the VM. The source ZIP must contain this repository revision, including `analyzer/` and the six `scripts/windows-worker-*.ps1` runtime files. The catalog ZIP must contain exactly one materialized algorithm-v3 catalog root.

Run locally from an elevated Windows PowerShell prompt, or use the same command as the Custom Script Extension `commandToExecute`:

```powershell
.\windows-worker-bootstrap.ps1 `
  -SourceArchivePath .\synth-endpoint.zip `
  -SourceArchiveSha256 '<trusted-64-hex-source-sha256>' `
  -CatalogArchivePath .\phase0-catalog.zip `
  -CatalogArchiveSha256 '<trusted-64-hex-catalog-sha256>' `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable 'C:\Users\qaadmin\AppData\Local\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe' `
  -TargetUser "$env:COMPUTERNAME\qaadmin" `
  -TaskName 'Innervision Synth Worker' `
  -DisplayRecoveryTaskName 'Innervision Display Recovery' `
  -TargetEnvironment stage
```

Custom Script Extension runs as LocalSystem in Session 0. The bootstrap does not run GUI work there. It first registers and runs `Innervision Display Recovery` for the specified local account with an interactive-token, at-logon principal; its exact action is `%SystemRoot%\System32\DisplaySwitch.exe /external`. It then registers the Python worker for the same interactive user with an at-logon trigger delay of 30 seconds (`PT30S`). During cutover it also waits 30 seconds after the display task completes before starting the worker, so the worker's fail-closed GUI preflight observes the selected display. The target user must therefore be logged on during deployment. No password is accepted or stored.

Both archive hashes are checked before extraction. The script uses traversal-safe extraction, creates a venv with `C:\Python312\python.exe`, installs the analyzer and the minimal Windows worker runtime from the public credential-free PyPI index, validates the catalog through `analyzer.worker.load_catalog_entries`, and stages `source`, `catalog`, `venv`, and `scripts` under `C:\qa\phase0-v3`. A single same-volume rename promotes the complete bundle to `current`; `output` remains outside the bundle so checkpoints and JSONL state survive upgrades.

Only after staging succeeds does the bootstrap stop and disable `InnervisionSynth24x7`. The legacy task and display-recovery task are retained. The new worker is deterministic-only, has an unlimited execution duration and a one-minute outer Task Scheduler restart policy, and contains no API key, SAS, bearer token, or other credential in its action. Its canonical launcher supplies the inner 5-to-60-second Python restart loop. `C:\qa\phase0-v3\setup.json` records non-secret deployment paths, archive hashes, package requirements, target identity, catalog count, `display_recovery_task_name`, and `worker_trigger_delay_seconds`; the same compact JSON record is emitted to standard output for extension status collection. A cutover failure stops the new worker, restores the previous `current` bundle when present, and re-enables and starts the legacy task without removing display recovery.

To roll back an otherwise successful deployment, run:

```powershell
C:\qa\phase0-v3\current\scripts\windows-worker-rollback.ps1 `
  -TaskName 'Innervision Synth Worker' `
  -OldTaskName InnervisionSynth24x7
```

Rollback stops and disables the new worker, then re-enables and starts the retained legacy task. It intentionally keeps the worker, legacy, and display-recovery task definitions and all Phase 0 v3 artifacts for diagnosis or roll-forward. Display recovery remains useful to legacy playback after reboot.

### Windows qualification and soak summary

Operators invoke the deployed `windows-worker-qualify-launch.ps1` wrapper from an elevated Windows PowerShell process or LocalSystem automation while the configured target user is logged on. The wrapper validates the fixed non-secret `C:\qa\phase0-v3\setup.json` record and link-free installed paths, then creates one unique triggerless temporary task for that target user's existing `Interactive` token at `Highest` run level. The task invokes the internal `windows-worker-qualify.ps1` harness with only the closed mode and bounded network duration. No password, token, credential object, arbitrary path, or opaque argument string is accepted or stored.

Before qualification, use `Snapshot` or Windows Display Settings to verify that exactly one 1920×1080 display is active. When extra displays are known to be usbmmidd virtual monitors, an administrator can run `.\deviceinstaller64.exe enableidd 0` manually once per known extra monitor, checking after each invocation and stopping when one remains. If no usbmmidd display remains, run `.\deviceinstaller64.exe enableidd 1` once. Never disable an unknown or physical display, and never place `enableidd 0` in a normal startup, bootstrap, worker, or display-recovery task; the qualification harness reports this recommendation but does not execute it.

```powershell
$qualify = 'C:\qa\phase0-v3\current\scripts\windows-worker-qualify-launch.ps1'
& $qualify -Mode Snapshot
& $qualify -Mode WorkerCrash
& $qualify -Mode SynthCrash
& $qualify -Mode DesktopCrash
& $qualify -Mode RdpDisconnect
& $qualify -Mode NetworkOutage -NetworkOutageSeconds 30
& $qualify -Mode DiskPressure
& $qualify -Mode AuthExpiry
```

Crash recovery is required in less than 120 seconds. Worker, Synth, and Desktop targets come only from a structurally valid heartbeat no more than 45 seconds old, and every PID must pass exact executable-path and current interactive-session validation through `Get-Process` both when selected and immediately before termination. Inaccessible process paths fail closed; WMI enumeration and process command lines are not used. `WorkerCrash` does not start or restart the scheduled task: it relies on the still-running canonical launcher and passes only after a different worker PID publishes a fresh post-fault heartbeat. A Synth crash request waits at most 119 seconds through cooldown heartbeats with a null Synth PID for a fresh active attempt. For `RdpDisconnect`, the configured qaadmin user must have an active RDP desktop; the elevated temporary task uses `tscon <session-id> /dest:console` to transfer that still-live session to the console, starts the validated display-recovery task, and requires the production GUI probe plus console ownership, input desktop, Explorer, exactly one active monitor, and exact 1920×1080 dimensions before it starts judging new heartbeat, exact Desktop-process, and capture-artifact evidence. It never logs off the session. The outbound firewall fault is scoped to the qualified Desktop executable for at most 60 seconds and is removed in `finally`. Disk qualification runs production retention against 4 KiB in a unique tree under the install root. Auth expiry passes an explicitly empty environment to the production target-auth probe and cannot contact a live endpoint.

The wrapper serializes concurrent launches, records the original end-of-file cursor, and waits under a mode-specific 120–300 second deadline for exactly one new `output\qualification.jsonl` record and completion of its task. It verifies that the task result agrees with the record status, emits that exact JSON line as its only standard output, and in `finally` stops if necessary and unregisters only the task matching its unique name, description, principal SID, and action. Task Scheduler principal and trigger names are compared through their translated SID because Windows can normalize `MACHINE\user` to `user`.

Every invocation appends `output\qualification.jsonl` using schema `innervision-phase0-windows-qualification/v1`. Records contain task results, exact-role PIDs, display/session measurements, telemetry deltas, recovery time, cleanup state, a best-effort failed-upload count, and a closed sanitized internal `failure_detail` on failure; they exclude command lines, environment values, credentials, URLs, response bodies, and external exception text. Terminal errors contain only the failure category and sanitized internal detail.

Summarize an explicit window with the deployed source artifact:

```powershell
C:\qa\phase0-v3\current\venv\Scripts\python.exe -I `
  C:\qa\phase0-v3\current\source\scripts\summarize-worker-soak.py `
  --output-root C:\qa\phase0-v3\output `
  --window-hours 72 `
  --pretty
```

The summary exits nonzero on failure. Phase 0 defaults require at least 99% process availability, a maximum 45-second heartbeat gap, at least one rotation, at least 95% action and capture success, every observed crash recovery below 120 seconds, and zero fatal events, failed qualifications, or malformed telemetry records. Crash recovery is marked unevaluated when no crash qualification falls inside the requested window.

`windows-synth-24x7.ps1` remains only for existing legacy actions, but this branch's artifact intentionally accepts algorithm-v3 manifests only. Rolling back to an older catalog requires rolling back to its matching older script artifact; do not pair an old catalog with the v3 reader.

Parser and static contract checks are standalone:

```powershell
pwsh -NoProfile -File .\scripts\windows-synth-24x7.Tests.ps1
pwsh -NoProfile -File .\scripts\windows-worker.Tests.ps1
```

## UI Styles

| Style | Description |
|-------|-------------|
| `modern` | Dark theme, rounded corners, smooth animations |
| `sap` | Classic 2000s enterprise software (SAP-like) |
| `dos` | 80s DOS terminal aesthetic |
| `win95` | Windows 95/98 classic look |

## Requirements

- Node.js 18+
- Python 3.9+
- npm

The scripts will automatically:
- Set up Python virtual environment
- Install dependencies
- Bundle the orchestrator with PyInstaller
