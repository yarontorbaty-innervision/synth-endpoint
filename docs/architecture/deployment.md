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
- No special permissions needed (unlike macOS Accessibility)

### VNC vs RDP
- **VNC recommended** for production automation (real console display)
- **RDP** causes negative window coordinates in virtual sessions
- TightVNC installation: `choco install tightvnc -y`

### Known Windows Issues
- `.cmd` files need `shell: true` in Node.js `spawn()`
- `cp1252` encoding can't handle emojis → all files use `encoding='utf-8'`
- `SIGSTOP`/`SIGCONT` don't exist → uses flag-file pause mechanism
- AWS deploy script is bash-only (not supported on Windows)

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
# Open firewall: port 5900
netsh advfirewall firewall add rule name="VNC" dir=in action=allow protocol=tcp localport=5900
```
