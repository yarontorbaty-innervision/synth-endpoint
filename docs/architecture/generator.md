# App Generator

> Creates complete Electron applications from workflow JSON definitions.

**Location**: `analyzer/analyzer/generator.py`

## What It Generates

For each workflow, the generator creates a complete Electron app:

```
output/<app-name>/
├── package.json                 # Electron config, build targets, extraResources
├── src/
│   ├── main/index.js           # Electron main process + HTTP control server
│   └── renderer/
│       ├── index.html          # App shell with control panel
│       ├── renderer.js         # Screen rendering + orchestrator controls
│       ├── styles.css          # UI style (SAP, Win95, Modern, etc.)
│       └── workflow.json       # Embedded workflow definition
└── orchestrator/
    ├── orchestrator_bundle.py  # Python orchestrator script
    ├── requirements.txt
    └── README.md
```

## UI Styles

| Style | CSS Variables | Aesthetic |
|-------|--------------|-----------|
| `sap` / `win2k` | Classic enterprise gray | SAP/Windows 2000 look |
| `win95` / `win98` | Silver with 3D borders | Windows 95/98 classic |
| `dos` / `terminal` | Blue background, mono font | DOS terminal |
| `modern` / `web` | Light theme, rounded corners | Modern SaaS |
| Default | Dark theme with accent colors | Cyberpunk corporate |

All styles center forms on screen with responsive layouts.

## Control Panel

Every generated app includes a bottom control bar:

```
▶ Play  ⏸ Pause  ■ Stop  ↺ Reset  [✓] Verify  [✓] Distractions  [20%]  [✓] Loop  Ready
```

- **Play**: Launches orchestrator as child process
- **Pause/Resume**: SIGSTOP/SIGCONT on Unix, flag-file on Windows
- **Stop**: Kills process, cleans up
- **Verify**: Enable VLM screenshot verification
- **Distractions**: Random workplace interruptions
- **Loop**: Restart workflow continuously

## HTTP Control Server (port 9876)

Generated apps run an HTTP server for orchestrator communication:

| Endpoint | Method | Returns |
|----------|--------|---------|
| `/status` | GET | `{screen, window: {x, y, titleBarHeight}, ready}` |
| `/elements` | GET | `{screen, window, elements: {id: {centerX, centerY, ...}}}` |
| `/navigate/:screenId` | POST | Navigates to screen |
| `/focus-window` | POST | Brings window to front |
| `/reset` | POST | Returns to first screen |
| `/highlight/:elemId` | POST | Flashes element highlight |

## Build Configuration

Generated `package.json` includes:
- `appId`: `com.innervision.synth.app` (consistent for permissions)
- `publish`: `null` (no auto-update)
- `extraResources`: orchestrator directory
- Targets: macOS (dmg, zip), Windows (nsis, portable)

## Element Rendering

Elements are rendered dynamically from the workflow JSON:

| Element Type | HTML Output |
|-------------|-------------|
| `text`, `password`, `email` | `<input>` with label |
| `select` | `<select>` with options |
| `button` | `<button>` with click handler |
| `date`, `number` | `<input type="...">` |
| `label`, `heading`, `icon` | `<span>` display |

Each element gets a `data-element-id` attribute for orchestrator targeting.

## Cross-Platform

All generated files use `encoding='utf-8'` for Windows compatibility. The main.js template detects `process.platform` and adjusts:
- Python command (`python3` vs `python`)
- PATH separator (`:` vs `;`)
- Pause mechanism (signals vs flag file)
- App close behavior
