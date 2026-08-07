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
- A persistent interactive user session and a healthy 1920×1080 display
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

Catalog enrichment happens once, before deployment. The running endpoint uses
finalized JSON, local Electron, and the Python orchestrator; it makes no LLM
calls.

```powershell
# Generate on a trusted build host. GEMINI_API_KEY is read from the environment,
# never from command-line arguments.
python scripts/generate-variation-catalog.py `
  --count 300 `
  --seed 20260806 `
  --apps `
  --enrich `
  --enrichment-model gemini-3.5-flash-lite `
  --enrichment-batch-size 20 `
  --enrichment-max-usd 10 `
  --enrichment-max-requests 2500 `
  --enrichment-max-slots 50000 `
  --output C:\qa\synth-catalog

# Run in the logged-in interactive user's session.
powershell -ExecutionPolicy Bypass -File scripts\windows-synth-24x7.ps1 `
  -CatalogRoot C:\qa\synth-catalog `
  -DesktopExe "$env:LOCALAPPDATA\InnervisionDesktop\app-0.3.5\Innervision Desktop.exe" `
  -MinRotationMinutes 5 `
  -MaxRotationMinutes 10
```

The worker validates manifest and source hashes before launch, avoids recently
used variants, supervises the Electron/orchestrator process tree, and restarts
Innervision Desktop 0.3.5 if needed. It uses the workflow's catalog seed for
reproducible human-like mouse paths, typing cadence, pauses, and distraction
choices.

Runtime metadata is stored under `rotator-output/`:

- `heartbeat.jsonl` — liveness, variant, process IDs, and deadline
- `state.jsonl` — catalog load, rotation, restart, and fatal-error events
- `runs/` — bounded per-rotation logs and orchestrator artifacts
- `STOP` — operator-created marker for a graceful stop

Run the worker from Task Scheduler with an `At log on` trigger, interactive
token logon type, restart-on-failure, and no execution time limit. A Windows
service or Azure Run Command runs in Session 0 and cannot truthfully drive the
interactive desktop.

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
