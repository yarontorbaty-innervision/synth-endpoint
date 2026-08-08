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

`innervision-analyze worker run` remains the public Python entry point. On Windows, `windows-worker-run.ps1` is the canonical thin launcher used by operators and Task Scheduler. It validates the executable, catalog, manifest, output, and STOP paths; pins `stage`, deterministic playback, seed `1`, and recent-history `12`; then propagates the CLI exit status without printing the argument vector.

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

The launcher resolves `innervision-analyze` by default. For an unpackaged source deployment, pass both `-PythonExecutable C:\qa\venv\Scripts\python.exe` and `-AnalyzerSourceRoot C:\qa\synth-endpoint\analyzer`; it then runs `python -m analyzer.cli worker run`. Omitting the CLI's `--max-rotations` keeps the scheduled worker running until the configured STOP marker appears. State streams to `state.jsonl`, `heartbeat.jsonl`, `outcomes.jsonl`, and `cost.jsonl`; `checkpoint.json` restores rotation history, failure counts, and quarantine deadlines after restart.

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

The task runs at that user's logon with the ScheduledTasks `Interactive` logon type (`TASK_LOGON_INTERACTIVE_TOKEN`), limited privileges, one-minute restart intervals, and no execution time limit. It never accepts or stores a task password. Provision any required user-scoped environment credentials before the target logon.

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
