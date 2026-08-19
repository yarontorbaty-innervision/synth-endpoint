# Deployment & Packaging

> How to build, bundle, and deploy Synth Endpoint apps.

## Synth Studio Packaging

### Build Commands

```bash
cd webapp
npm run build          # Full build for current platform
npm run build:mac      # macOS (.dmg + .zip)
npm run build:win      # Windows (.exe NSIS + portable)
npm run build:fast     # Fast dev build (no code signing)
```

### What Gets Bundled

The Studio app bundles everything needed to generate workflows:

```
Synth Endpoint Studio.app/Contents/Resources/
├── app.asar               # Electron app code
├── python/                # Standalone Python 3.11 + packages
│   ├── bin/python3        # (macOS) or python.exe (Windows)
│   └── lib/               # Standard library + pip packages
├── analyzer/              # Full analyzer package
│   └── analyzer/          # Python source
├── node/                  # Standalone Node.js 20
│   └── bin/               # (macOS) or root (Windows)
└── app-template/          # Pre-installed node_modules for generated apps
```

### Bundle Scripts

```bash
npm run bundle-python   # Download + install standalone Python
npm run bundle-node     # Download + install standalone Node.js
npm run bundle-all      # Both
```

## Generated App Packaging

### From Studio UI
1. Generate workflow → "Build for macOS" or "Build for Windows"
2. Studio runs `electron-builder` with the generated app

### From CLI
```bash
cd output/<app-name>
npm install
npx electron-builder --mac    # or --win
```

### Build Output

| Platform | Files |
|----------|-------|
| macOS | `dist/mac-arm64/*.app`, `dist/*.dmg` |
| Windows | `dist/Synth App Setup 1.0.0.exe` (NSIS), `dist/Synth App 1.0.0.exe` (portable) |

### Build Configuration

Generated `package.json` includes:
```json
{
  "build": {
    "appId": "com.innervision.synth.app",
    "productName": "Synth App",
    "publish": null,
    "extraResources": [
      {"from": "orchestrator", "to": "orchestrator"}
    ]
  }
}
```

The consistent `appId` means macOS accessibility permissions only need to be granted once.

## Windows Deployment

### Requirements
- Python 3.11+ (system-wide, for orchestrator)
- `pip install pyautogui pynput httpx pillow` (system-wide)
- One shared Electron runtime for source-app catalogs
- A persistent, non-Session-0 user session with Explorer owned by that same user
- A primary display of at least 1920×1080 with 96–240 DPI
- Exactly one active 1920×1080 display for the Phase 0 RDP-disconnect qualification
- At least 10 GiB free on the worker output volume
- Innervision Desktop whose product or file version exactly matches `0.3.5`
- No special permissions needed (unlike macOS Accessibility)

### VNC vs RDP
- **VNC recommended** for production automation (real console display)
- **RDP** changes the display/session geometry and can invalidate pointer calibration
- Use a signed indirect-display driver on headless VMs and pin it to 1920×1080
- TightVNC installation: `choco install tightvnc -y`
- TightVNC traffic is not encrypted; expose it only through a private tunnel or a source-IP `/32` firewall rule

### Known Windows Issues
- `.cmd` files need `shell: true` in Node.js `spawn()`
- `cp1252` encoding can't handle emojis → all files use `encoding='utf-8'`
- `SIGSTOP`/`SIGCONT` don't exist → uses flag-file pause mechanism
- AWS deploy script is bash-only (not supported on Windows)

## Windows 24/7 Catalog Worker

Catalog generation and optional enrichment happen once on a trusted build host. The canonical Phase 0 catalog is an immutable ten-scenario build; `catalog build` defaults to `10`, and the example pins that value for audit clarity. Larger counts are explicit stress or extended-rotation builds rather than the Phase 0 baseline. The running endpoint uses finalized JSON, a shared Electron runtime, the Python orchestrator, and the public `innervision-analyze worker run` command. Windows operators and Task Scheduler invoke that command through the secret-free `scripts/windows-worker-run.ps1` launcher. Its default is deterministic local playback and makes no runtime LLM calls.

```powershell
# Generate on a trusted build host. GEMINI_API_KEY is read from the environment,
# never from command-line arguments.
$env:GEMINI_API_KEY = '<gemini-api-key>'
innervision-analyze catalog build `
  --count 10 `
  --seed 20260806 `
  --apps `
  --enrich `
  --model gemini-3.5-flash-lite `
  --budget 10 `
  --target-environment stage `
  --output C:\qa\synth-catalog

# Run persistently in the logged-in interactive user's session.
.\scripts\windows-worker-run.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ManifestPath C:\qa\synth-catalog\manifest.json `
  -StopMarker C:\qa\rotator-output\STOP `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

The launcher validates its catalog, manifest, output, STOP, Electron, Desktop, analyzer, and launcher-record paths before invoking the CLI. It resolves an installed `innervision-analyze` executable by default; source deployments pass `-PythonExecutable` and `-AnalyzerSourceRoot` together to run `python -m analyzer.cli worker run`. These values are snapshotted once: invalid pre-launch configuration terminates the launcher, while a Python exit with STOP absent appends a fsynced non-secret `launcher.jsonl` record and relaunches the same snapshot after STOP-interruptible exponential backoff of 5 seconds through a 60-second cap. The worker then fails closed before reading the catalog manifest or starting a rotation. Required viability gates cover free disk on the output volume, an interactive primary display, and the configured Desktop executable. Optional target-auth and verified-model probes are enabled only by their corresponding non-secret options. A successful gate appends `preflight_passed` to `state.jsonl`; failures become controlled `ClickException` reasons without exposing probe response bodies or exception text.

Important runtime options and defaults are:

- `--min-free-gb 10`, `--min-display-width 1920`, and `--min-display-height 1080` define the required host gates.
- `--desktop-startup-stability-seconds 10` requires a newly launched Desktop process to remain healthy before a generated app starts.
- `--preflight-timeout-seconds 5` bounds each optional HTTP probe.
- `--target-auth-url` enables the target-auth probe. `--target-auth-token-env SYNTH_TARGET_AUTH_TOKEN` names the process environment variable containing its bearer credential; it never accepts the credential value.
- `--playback-mode deterministic` preserves local deterministic playback and ignores the `0.10` verification sample-rate default without requiring Gemini. `verified` requires an explicit `--gemini-model`; `--verify-sample-rate` defaults to `0.10` and accepts explicit `0..1` overrides.
- `--recent-history-count`, `--random-seed`, retry backoffs, quarantine thresholds, completion deadlines, heartbeat cadence, and cooldown bounds control selection and recovery without changing the catalog.
- `--retention-max-age-seconds 604800` and `--retention-max-bytes 21474836480` bound per-run artifacts. Cleanup never follows symlinks.
- `--stop-marker` overrides the default `OUTPUT_ROOT\STOP` operator marker.

Configure optional credentials only in the process environment:

```powershell
# Optional target-auth check. The URL is non-secret; the bearer value is not argv.
$env:SYNTH_TARGET_AUTH_TOKEN = '<dedicated-synthetic-token>'
.\scripts\windows-worker-run.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage `
  -TargetAuthUrl https://stage.example.internal/api/synthetic/health `
  -TargetAuthEnvironmentVariable SYNTH_TARGET_AUTH_TOKEN

# Optional verified playback. Deterministic mode does not probe or require Gemini.
$env:GEMINI_API_KEY = '<gemini-api-key>'
.\scripts\windows-worker-run.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage `
  -PlaybackMode verified `
  -GeminiModel gemini-3.5-flash-lite `
  -VerifySampleRate 0.10
```

The target credential is sent only as `Authorization: Bearer ...`; the Gemini credential is sent only as `X-goog-api-key`. Redirects are rejected, probe response bodies are never logged, and HTTP exception/state messages are sanitized. The target credential is never inherited by Desktop or generated apps. Deterministic apps inherit no credential-like environment variables; verified apps inherit only `GEMINI_API_KEY`, which the orchestrator requires, and never receive it in argv. The CLI has no `--api-key`, `--gemini-key`, bearer-token, password, or cloud-credential value option.

After the gates pass, the worker validates the manifest and source hashes, restores its crash-safe checkpoint, avoids recently used variants, supervises and tears down the Electron/orchestrator process tree, retries bounded failures, quarantines repeatedly failing scenarios, and keeps Innervision Desktop healthy. Completion deadlines derive from each catalog duration estimate and remain capped by `--max-completion-seconds`.

Omit `--max-rotations` for the persistent Task Scheduler mode. The Python process streams lifecycle and results to JSONL until STOP; the canonical launcher stays resident across unexpected Python exits and itself exits cleanly when STOP appears. Use a bounded smoke test during deployment to get a concise human or JSON terminal summary:

```powershell
innervision-analyze worker run `
  --catalog-root C:\qa\synth-catalog `
  --output-root C:\qa\rotator-output `
  --electron-executable C:\qa\electron\electron.exe `
  --desktop-executable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  --target-environment stage `
  --max-rotations 1 `
  --json
```

Runtime metadata is stored under `rotator-output/`:

- `heartbeat.jsonl` — phase, liveness, scenario, worker/Synth/Desktop process IDs, deadline, and STOP state
- `state.jsonl` — preflight, catalog load, selection, retry, quarantine, retention, and controlled fatal events
- `outcomes.jsonl` — one safe terminal record per attempt
- `cost.jsonl` — validated per-attempt LLM usage and estimated-cost rollups
- `launcher.jsonl` — versioned timestamp, Python exit code, restart count, and bounded backoff only
- `checkpoint.json` — atomic rotation, recent-selection, failure-count, and quarantine state
- `runs/` — age/size-bounded per-attempt logs and orchestrator artifacts
- `STOP` — default operator-created marker for a graceful stop

Register the worker from the intended logged-in account. The registration script resolves all non-secret paths and writes an action that invokes the canonical launcher:

```powershell
.\scripts\windows-worker-register.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -OutputRoot C:\qa\rotator-output `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -TargetEnvironment stage
```

The resulting current-user task has an `At log on` trigger, the ScheduledTasks `Interactive` logon type (`TASK_LOGON_INTERACTIVE_TOKEN`), limited run level, `IgnoreNew` multiple-instance behavior, restart-on-failure, and no execution time limit. The launcher is the inner Python recovery layer; Task Scheduler remains the outer recovery layer if PowerShell itself exits. Python's crash-released `.worker.lock` prevents a second worker from running. The task has no password, credential, or opaque argument parameter. Required credentials must be provisioned in the user's inherited environment before logon; they are never stored in the task action. A Windows service or Azure Run Command runs in Session 0 and cannot truthfully drive the interactive desktop.

### Azure Custom Script Extension cutover

Use `scripts/windows-worker-bootstrap.ps1` to deploy the committed Phase 0 worker from immutable archives. The VM prerequisites are Python 3.12 at `C:\Python312\python.exe`, working Electron and Innervision Desktop installations, the target local account (default `COMPUTERNAME\qaadmin`) logged into its desktop session, and the retained `InnervisionSynth24x7` task. The script requires explicit paths for Electron and Desktop because Custom Script Extension runs as LocalSystem and its `LOCALAPPDATA` does not belong to the interactive user.

Package the repository revision as one ZIP and the materialized algorithm-v3 catalog as a second ZIP. The source archive must contain all six committed `scripts/windows-worker-*.ps1` runtime files, including the qualification harness and operator launcher, plus `scripts/windows-synth-fullscreen.ps1`; bootstrap requires and copies each into the promoted bundle. Distribute each SHA-256 independently through the deployment configuration or release metadata. A hash calculated from an archive after it is downloaded to the endpoint is not a trust check.

Configure Custom Script Extension to download `windows-worker-bootstrap.ps1`, the source ZIP, and the catalog ZIP. Put any private `fileUris` and `commandToExecute` in protected settings, or use the extension's managed identity support; the command itself contains only local paths and public configuration. Do not pass an API key, SAS, bearer token, package-index credential, or other secret to the script.

The extension command and an elevated local-archive deployment use the same invocation:

```powershell
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass `
  -File .\windows-worker-bootstrap.ps1 `
  -SourceArchivePath .\synth-endpoint.zip `
  -SourceArchiveSha256 '<trusted-64-hex-source-sha256>' `
  -CatalogArchivePath .\phase0-catalog.zip `
  -CatalogArchiveSha256 '<trusted-64-hex-catalog-sha256>' `
  -Root C:\qa\phase0-v3 `
  -PythonExecutable C:\Python312\python.exe `
  -ElectronExecutable C:\qa\electron\electron.exe `
  -DesktopExecutable 'C:\Users\qaadmin\AppData\Local\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe' `
  -TargetUser "$env:COMPUTERNAME\qaadmin" `
  -TaskName 'Innervision Synth Worker' `
  -DisplayRecoveryTaskName 'Innervision Display Recovery' `
  -FullscreenTaskName 'Innervision Synth Fullscreen' `
  -FullscreenCropBottomPixels 200 `
  -TargetEnvironment stage
```

The bootstrap verifies both ZIP hashes before extracting either one, rejects traversal, link, duplicate-path, oversized, and reserved-device entries, and normalizes the archive roots. It creates a staged venv, uses isolated pip against `https://pypi.org/simple` to install the local analyzer plus the minimal worker runtime, imports the CLI, and validates the staged catalog through `analyzer.worker.load_catalog_entries`. No package-index credential is consumed.

The active layout is:

```text
C:\qa\phase0-v3\
  current\
    source\
    catalog\
    venv\
    scripts\
  output\
  .rollback\
  .failed\
  setup.json
```

`source`, `catalog`, `venv`, and `scripts` are promoted together by one same-volume directory rename. The output root is stable across releases. Before promotion, the script verifies that `output\STOP` is absent. It then stops and disables—but does not delete—`InnervisionSynth24x7`, promotes the bundle, repeats import and catalog validation from the promoted paths, and registers `Innervision Display Recovery` for the target user's interactive token. That at-logon task runs the exact action `%SystemRoot%\System32\DisplaySwitch.exe /external`.

After display recovery succeeds, bootstrap registers and starts `Innervision Synth Fullscreen` in the same interactive session. The watcher accepts only the configured Electron image, the exact `--synth-worker` marker, and its own session ID. It removes the native menu and frame, fixes the visible viewport at 1920×1080, and extends the window by `FullscreenCropBottomPixels` (default 200) so the generated app's operator-only playback panel is outside the captured display. It writes only compact process/session/window events to `output\fullscreen-watchdog.log`. Do not edit generated catalog files to hide controls: the worker intentionally rejects those changes as `app_hash_mismatch`.

Bootstrap then registers `Innervision Synth Worker` for the same user with a 30-second at-logon trigger delay (`PT30S`) and waits the same 30 seconds before its immediate cutover start. The delay lets display selection and fullscreen recovery settle before the worker's fail-closed GUI preflight. The worker action pins deterministic playback, contains no secret, runs without a duration limit, uses the canonical launcher's 5-to-60-second inner Python recovery loop, and retains one-minute Task Scheduler recovery for launcher failure. Because an interactive token must already exist, inability to run display recovery, keep the fullscreen watcher running, or reach the worker task's running state is a failed deployment, not a deferred Session 0 launch.

`setup.json` is written atomically and contains only non-secret deployment metadata, including `display_recovery_task_name`, `fullscreen_task_name`, `fullscreen_crop_bottom_pixels`, and `worker_trigger_delay_seconds`; the bootstrap also emits the same record as compact JSON on standard output for extension status collection. It does not record archive download locations, an argv transcript, process environment values, or extension settings. Any failure after cutover begins stops and disables the new worker and fullscreen tasks, restores the prior `current` bundle if one existed, and re-enables and starts the retained legacy task. The display-recovery task remains registered because it also protects legacy playback after reboot.

For an explicit rollback after a successful cutover:

```powershell
C:\qa\phase0-v3\current\scripts\windows-worker-rollback.ps1 `
  -TaskName 'Innervision Synth Worker' `
  -FullscreenTaskName 'Innervision Synth Fullscreen' `
  -OldTaskName InnervisionSynth24x7
```

The rollback script retains the worker, fullscreen, legacy, and display-recovery task definitions and all deployment artifacts. It stops and disables the fullscreen and new worker tasks before enabling and starting `InnervisionSynth24x7`, preventing both workers from being launched at the next logon while preserving display recovery for legacy playback.

### Windows Phase 0 qualification

The promoted bundle includes the internal `windows-worker-qualify.ps1` harness and the operator-facing `windows-worker-qualify-launch.ps1` wrapper. Invoke the wrapper from elevated Windows PowerShell or LocalSystem automation while the configured target user is logged on. It validates the fixed non-secret setup record and installed link-free paths, then starts the harness through one unique triggerless scheduled task using that target user's existing `Interactive` token at `Highest` run level. This lets an administrator or Session 0 control plane run privileged fault modes in the real desktop without accepting or storing a password.

First use `Snapshot` or Windows Display Settings to verify one active 1920×1080 monitor. If extra displays are confirmed usbmmidd virtual monitors, run `.\deviceinstaller64.exe enableidd 0` manually from the usbmmidd directory once per known extra monitor, inspecting the display topology after each command and stopping at one. If that leaves none, run `.\deviceinstaller64.exe enableidd 1` once. Do not disable unknown or physical displays, and do not automate `enableidd 0` in normal startup: bootstrap and the worker never remove monitors, while qualification only emits a diagnostic recommendation.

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

The wrapper and harness have no root, task-name, PID, executable, URL, credential-value, password, token, or opaque-argument input. They accept only the same closed mode set and a 1–60 second network duration. Before any fault the harness validates the installed setup schema, exact `C:\qa\phase0-v3\current` paths, qualified Desktop 0.3.5 executable, scheduled-task principal, and complete task action. Task Scheduler can return `user` after registration with `MACHINE\user`, so principal and trigger identities are translated and compared to `setup.json`'s validated `target_user_sid`; task names, paths, action text, trigger shape and delay, logon type, and run level remain exact. A structurally valid heartbeat no more than 45 seconds old is the only source of Worker, Synth, and Desktop PIDs. Each candidate is resolved with exact-PID `Get-Process`, filtered if its path is inaccessible, and accepted only when its executable path matches the role-specific setup path and its session matches the current interactive qualification session. The harness rereads and revalidates that heartbeat immediately before termination; it never enumerates WMI processes or trusts process command lines. Synth targeting waits within a 119-second bound when a cooldown heartbeat correctly publishes a null Synth PID, and accepts only a fresh `attempt_running` heartbeat.

Each mode is bounded and repeatable:

- `Snapshot` records state without injecting a fault.
- `WorkerCrash`, `SynthCrash`, and `DesktopCrash` terminate one exact PID and require a new exact-role process plus a post-fault heartbeat in less than 120 seconds. `WorkerCrash` never starts or restarts the scheduled task; it specifically qualifies recovery by the still-running canonical launcher.
- `RdpDisconnect` must run elevated in the qaadmin RDP session. It invokes `tscon <session-id> /dest:console`, verifies that the same still-live session owns the active console, starts the exact retained display-recovery task, and then requires the production GUI probe, input desktop, Explorer, one active monitor, and exact 1920×1080 dimensions. Only heartbeat, exact Desktop-process, and capture artifacts newer than that preflight count toward continuity, all within the original 119-second bound. No session is logged off.
- `NetworkOutage` creates one temporary persistent-policy outbound block for only the qualified Desktop executable, verifies that it reached ActiveStore, waits at most 60 seconds, and removes it from both effective and persistent policy in `finally`.
- `DiskPressure` creates only 4 KiB under a unique `qualification-tmp` tree, invokes `analyzer.worker.prune_output_retention` with a 1 KiB limit, and removes the tree in `finally`. It never consumes free space to simulate a full drive.
- `AuthExpiry` calls the production target-auth probe with an explicitly empty environment and a reserved `.invalid` synthetic URL. The expected missing-credential failure occurs before networking and no live credential is read.

The wrapper serializes launch attempts, snapshots the qualification file's byte cursor before starting the task, and applies a mode-specific 120–300 second deadline. It accepts exactly one new complete UTF-8 JSONL record, verifies its schema, mode, timestamps, non-secret shape, and agreement with Task Scheduler's `LastTaskResult`, and emits that unchanged JSON line as its only standard output. Its `finally` path stops a still-running task and unregisters only the unique temporary name whose description, target SID, elevated interactive principal, and exact action still match; it never scans, stops, or unregisters another qualification task.

Every attempt appends a compact non-secret `innervision-phase0-windows-qualification/v1` record to `C:\qa\phase0-v3\output\qualification.jsonl`. The record includes before/after UTC timestamps, task state and last result, exact-role PIDs, display/session measurements, heartbeat/outcome/state deltas, recovery seconds, cleanup state, a best-effort count of files in Desktop failed-upload directories, and on failure a closed sanitized internal `failure_detail`. It never records command lines, environment contents, bearer values, URLs, HTTP bodies, or external exception text; the terminal error likewise contains only the failure category and sanitized internal detail.

Evaluate a fixed UTC interval with `scripts/summarize-worker-soak.py`:

```powershell
C:\qa\phase0-v3\current\venv\Scripts\python.exe -I `
  C:\qa\phase0-v3\current\source\scripts\summarize-worker-soak.py `
  --output-root C:\qa\phase0-v3\output `
  --start 2026-08-08T00:00:00Z `
  --end 2026-08-11T00:00:00Z `
  --pretty
```

The versioned JSON summary covers heartbeat, outcomes, state, and qualification streams. Phase 0 passes at 99% or greater process availability, a 45-second or smaller maximum heartbeat gap, one or more rotations, 95% or greater action and capture success, every observed crash recovery strictly below 120 seconds, and zero fatal events, qualification failures, or JSONL parse errors. A missing crash qualification is reported as unevaluated rather than fabricated as a recovery; run all crash modes inside the reporting window before treating the soak as fully qualified.

`scripts/windows-synth-24x7.ps1` remains a compatibility path for already-deployed scheduled tasks until their CLI cutover. The current artifact deliberately reads algorithm-v3 manifests only, including their explicit entry environment allowlists, finite positive duration/weight fields, and bound catalog identity. An old-catalog rollback must restore its matching old script artifact. Do not use the compatibility path for new deployments; migrate each task to the launcher, verify its checkpoint and JSONL output, then retire the old action.

## AWS Deployment

Currently macOS/Linux only (uses bash script):

```bash
# From Studio UI: Deploy to AWS button
# Creates EC2 instance with:
#   - Amazon Linux 2 AMI
#   - Security group with ports 22, 3456
#   - SSH key authentication
```

## Environment Setup

### macOS
```bash
# Grant permissions (one-time)
System Settings → Privacy & Security → Accessibility → Terminal ✓
System Settings → Privacy & Security → Screen Recording → Terminal ✓
```

### Windows
```powershell
# No special permissions needed
# Install Python packages globally for orchestrator
pip install pyautogui pynput httpx pillow

# For VNC automation
choco install tightvnc -y
# Restrict any temporary VNC rule to the operator's current IP.
New-NetFirewallRule -DisplayName "Synth VNC" -Direction Inbound `
  -Action Allow -Protocol TCP -LocalPort 5900 -RemoteAddress "<operator-ip>/32"
```
