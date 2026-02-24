# Synth Endpoint Studio

> Electron-based UI for workflow generation, app packaging, and session management.

**Location**: `webapp/`

## Architecture

```
webapp/src/
├── main/
│   ├── index.js      # Main process: IPC handlers, Python spawning, packaging
│   └── preload.js    # Context bridge exposing synth API to renderer
└── renderer/
    ├── index.html    # UI layout with cards, modals, presets
    ├── renderer.js   # State management, generation flow, 24/7 mode
    ├── presets.js    # Business/style/workflow preset definitions
    └── styles.css    # Cyberpunk-corporate design system
```

## Features

### Generation Modes
- **Prompt-only** — Generate workflows from text descriptions
- **Video-only** — Extract workflows from screen recordings (VLM)
- **Video + Extend** — Analyze video then extend with LLM variations

### Presets
- **Business types**: Restaurant, Medical, Retail, Manufacturing, Finance, Logistics, Hospitality, Legal, Construction, Education
- **UI styles**: DOS, Windows 3.1, Windows 95, Windows 2000/XP, SAP, Office, Web 2000s, Modern, Material, Terminal
- **Workflow types**: Payment, Inventory, Customer, Order, Invoice, HR, Report, Scheduling

### 24/7 Continuous Mode
Automatically generates random apps and runs them in a loop:
1. Randomly picks business type, style, and workflow type
2. Generates workflow via LLM agent
3. Packages into native app (macOS .app or Windows .exe)
4. Launches the app
5. Repeats indefinitely

## IPC Handlers (main process)

| Handler | Purpose |
|---------|---------|
| `generate-session` | Spawn Python CLI to generate workflow + optional app |
| `package-app` | Run electron-builder to create distributable |
| `run-packaged-app` | Launch built app (macOS: `open -a`, Windows: direct exe) |
| `download-workflow` | Save workflow JSON to user location |
| `open-folder` | Open output folder in Finder/Explorer |
| `deploy-to-aws` | AWS EC2 deployment (macOS/Linux only) |
| `check-dependencies` | Verify Python venv, Ollama, AWS CLI |
| `get-recent-sessions` | List past generated sessions |

## Preload Bridge (`synth` API)

Exposed to renderer via `contextBridge.exposeInMainWorld('synth', ...)`:
- `platform`, `isWindows`, `isMac` — Platform detection
- `generateSession(options)` — Trigger generation
- `packageApp({appPath, platform})` — Build distributable
- `runPackagedApp({distPath, loop, verify, distractions})` — Launch built app
- `onProgress(callback)` — Stream generation output
- `checkDependencies()` — Status check

## Platform Compatibility

| Feature | macOS | Windows |
|---------|-------|---------|
| Bundled Python path | `python/bin/python3` | `python/python.exe` |
| Bundled Node path | `node/bin/node` | `node/node.exe` |
| Venv activation | `venv/bin/python` | `venv/Scripts/python.exe` |
| PATH separator | `:` | `;` |
| npm spawn | Direct | `shell: true` (for .cmd) |
| Title bar style | `hiddenInset` | Default |
| App launch | `open -a` | Direct exe spawn |

## Build Commands

```bash
npm start           # Development
npm run build       # Full build (current platform)
npm run build:mac   # macOS build
npm run build:win   # Windows build
npm run build:fast  # Fast dev build (no code signing)
```
