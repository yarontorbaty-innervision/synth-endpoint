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

The launcher validates its catalog, manifest, output, STOP, Electron, Desktop, and analyzer paths before invoking the CLI. It resolves an installed `innervision-analyze` executable by default; source deployments pass `-PythonExecutable` and `-AnalyzerSourceRoot` together to run `python -m analyzer.cli worker run`. The worker then fails closed before reading the catalog manifest or starting a rotation. Required viability gates cover free disk on the output volume, an interactive primary display, and the configured Desktop executable. Optional target-auth and verified-model probes are enabled only by their corresponding non-secret options. A successful gate appends `preflight_passed` to `state.jsonl`; failures become controlled `ClickException` reasons without exposing probe response bodies or exception text.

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

Omit `--max-rotations` for the persistent Task Scheduler mode. It streams lifecycle and results to JSONL until the STOP marker appears. Use a bounded smoke test during deployment to get a concise human or JSON terminal summary:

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

- `heartbeat.jsonl` — phase, liveness, scenario, process IDs, deadline, and STOP state
- `state.jsonl` — preflight, catalog load, selection, retry, quarantine, retention, and controlled fatal events
- `outcomes.jsonl` — one safe terminal record per attempt
- `cost.jsonl` — validated per-attempt LLM usage and estimated-cost rollups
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

The resulting current-user task has an `At log on` trigger, the ScheduledTasks `Interactive` logon type (`TASK_LOGON_INTERACTIVE_TOKEN`), limited run level, restart-on-failure, and no execution time limit. It has no password, credential, or opaque argument parameter. Required credentials must be provisioned in the user's inherited environment before logon; they are never stored in the task action. A Windows service or Azure Run Command runs in Session 0 and cannot truthfully drive the interactive desktop.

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
