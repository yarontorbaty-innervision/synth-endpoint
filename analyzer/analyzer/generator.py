"""
Electron app generator - Python interface.

Generates Electron apps from workflow definitions.
"""
# ruff: noqa: E501

from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _as_text(value: Any, default: str = "") -> str:
    """Return an LLM-provided scalar as display-safe source text."""
    if value is None:
        return default
    return str(value)


def _javascript_literal(value: Any, *, indent: int | None = None) -> str:
    """Serialize data for an external JavaScript file without HTML-significant bytes."""
    return (
        json.dumps(value, ensure_ascii=True, indent=indent)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _javascript_json_parse(value: Any, *, indent: int | None = None) -> str:
    """Return a JSON.parse expression whose input is an inert JavaScript string."""
    serialized = _javascript_literal(value, indent=indent)
    return f"JSON.parse({_javascript_literal(serialized)})"


def _screen_id(screen: dict[str, Any]) -> str:
    """Canonical screen id: support both id and screen_id (SAP/enterprise schema)."""
    return _as_text(screen.get("id") or screen.get("screen_id"))


def _screen_name(screen: dict[str, Any]) -> str:
    """Canonical screen name: support both name and screen_name."""
    return _as_text(screen.get("name") or screen.get("screen_name") or _screen_id(screen))


def _element_id(e: dict[str, Any]) -> str:
    """Canonical element id: support both id and element_id (SAP/enterprise schema)."""
    return _as_text(e.get("id") or e.get("element_id"))


def _element_type(e: dict[str, Any]) -> str:
    """Canonical element type: support both type and element_type."""
    return _as_text(e.get("type") or e.get("element_type") or "text").lower()


def _humanize_label(element_id: str) -> str:
    """Turn element_id into a readable label (e.g. verification_code_input -> Verification code)."""
    if not element_id:
        return ""
    # Strip common suffixes so we don't get "Verification code input"
    for suffix in ("_input", "_field", "_dropdown", "_label", "_button", "_btn", "_checkbox"):
        if element_id.lower().endswith(suffix):
            element_id = element_id[: -len(suffix)]
            break
    return element_id.replace("_", " ").strip().title() or ""


def _is_login_screen(screen: dict[str, Any]) -> bool:
    """Identify authentication views that should use the minimal shell."""
    identity = f"{_screen_id(screen)} {_screen_name(screen)}".lower()
    normalized = identity.replace("_", " ").replace("-", " ")
    return any(
        marker in normalized
        for marker in ("login", "log in", "sign in", "signin", "sign on", "authentication")
    )



def find_npm() -> str:
    """Find npm executable - prefer bundled Node.js version."""
    import platform
    is_win = platform.system() == 'Windows'
    npm_name = 'npm.cmd' if is_win else 'npm'

    # Check for bundled Node.js in Synth Studio resources
    bundled_paths = []

    # Environment variable override (only if set)
    if os.environ.get('SYNTH_NPM_PATH'):
        bundled_paths.append(Path(os.environ['SYNTH_NPM_PATH']))

    if is_win:
        # Packaged app location (Windows: node/npm.cmd)
        if os.environ.get('SYNTH_NODE_PATH'):
            bundled_paths.append(Path(os.environ['SYNTH_NODE_PATH']) / npm_name)
    else:
        # Packaged app location (only if SYNTH_NODE_PATH is set)
        if os.environ.get('SYNTH_NODE_PATH'):
            bundled_paths.append(Path(os.environ['SYNTH_NODE_PATH']) / 'bin' / 'npm')

        # Development and system locations
        bundled_paths.extend([
            Path(__file__).parent.parent.parent.parent / 'webapp' / 'node-bundle' / 'node' / 'bin' / 'npm',
            Path('/usr/local/bin/npm'),
            Path('/opt/homebrew/bin/npm'),
        ])

    for npm_path in bundled_paths:
        if npm_path.is_file():
            return str(npm_path)

    # Fall back to PATH
    return npm_name


def generate_electron_app(
    workflow_path: Path,
    output_dir: Path,
    install_deps: bool = True,
    bundle_orchestrator: bool = True
) -> Path:
    """
    Generate an Electron app from a workflow definition.

    Args:
        workflow_path: Path to workflow JSON file
        output_dir: Directory to generate app in
        install_deps: Whether to run npm install
        bundle_orchestrator: Whether to create bundled orchestrator executable

    Returns:
        Path to generated app directory
    """
    # Load workflow
    with open(workflow_path) as f:
        workflow = json.load(f)

    # Create output directory
    output_dir.mkdir(parents=True, exist_ok=True)

    # Generate using Python (simpler than calling TypeScript)
    generator = PythonAppGenerator(workflow, output_dir)
    generator.generate()

    # Install dependencies
    if install_deps:
        import platform
        npm_cmd = find_npm()
        is_win = platform.system() == 'Windows'
        print("📦 Installing dependencies...")
        result = subprocess.run(
            [npm_cmd, "install"],
            cwd=output_dir,
            capture_output=True,
            text=True,
            shell=is_win  # Required on Windows for .cmd files
        )
        if result.returncode != 0:
            print(f"⚠️  npm install failed: {result.stderr[:200] if result.stderr else 'Unknown error'}")
            raise FileNotFoundError("npm not found or install failed. Make sure Node.js is installed.")

    # Bundle orchestrator
    if bundle_orchestrator:
        print("🔧 Bundling orchestrator...")
        bundle_orchestrator_executable(output_dir / "orchestrator")

    print(f"✅ App generated: {output_dir}")
    return output_dir


def find_pyinstaller() -> str:
    """Find pyinstaller executable - prefer bundled Python's version."""
    import platform
    is_win = platform.system() == 'Windows'
    exe_name = 'pyinstaller.exe' if is_win else 'pyinstaller'

    # Check for bundled Python in Synth Studio resources
    bundled_paths = []

    if is_win:
        # Windows: Scripts directory
        if os.environ.get('SYNTH_PYTHON_PATH'):
            bundled_paths.append(Path(os.environ['SYNTH_PYTHON_PATH']) / 'Scripts' / exe_name)
    else:
        # macOS/Linux: bin directory
        if os.environ.get('SYNTH_PYTHON_PATH'):
            bundled_paths.append(Path(os.environ['SYNTH_PYTHON_PATH']) / 'bin' / 'pyinstaller')

        # Development and system locations
        bundled_paths.extend([
            Path(__file__).parent.parent.parent.parent / 'webapp' / 'python-bundle' / 'python' / 'bin' / 'pyinstaller',
            Path('/usr/local/bin/pyinstaller'),
            Path('/opt/homebrew/bin/pyinstaller'),
        ])

    for pyinstaller_path in bundled_paths:
        if pyinstaller_path.is_file():
            return str(pyinstaller_path)

    # Fall back to PATH
    return exe_name


def bundle_orchestrator_executable(orchestrator_dir: Path) -> Path | None:
    """
    Bundle the orchestrator Python script into a standalone executable.

    Args:
        orchestrator_dir: Directory containing orchestrator_bundle.py

    Returns:
        Path to bundled executable, or None if bundling failed
    """
    script_path = orchestrator_dir / "orchestrator_bundle.py"
    if not script_path.exists():
        print("   ⚠️  No orchestrator script found")
        return None

    import platform
    exe_name = "orchestrator.exe" if platform.system() == "Windows" else "orchestrator"
    output_exe = orchestrator_dir / exe_name

    pyinstaller_cmd = find_pyinstaller()

    try:
        # Run PyInstaller
        result = subprocess.run(
            [
                pyinstaller_cmd,
                "--onefile",
                "--clean",
                "--noconfirm",
                "--distpath", str(orchestrator_dir),
                "--workpath", str(orchestrator_dir / "build"),
                "--specpath", str(orchestrator_dir / "build"),
                "--name", exe_name.replace(".exe", ""),
                str(script_path)
            ],
            cwd=orchestrator_dir,
            capture_output=True,
            text=True
        )

        if result.returncode == 0 and output_exe.exists():
            print(f"   ✓ Bundled: {output_exe}")
            # Clean up build artifacts
            build_dir = orchestrator_dir / "build"
            if build_dir.exists():
                shutil.rmtree(build_dir)
            return output_exe
        else:
            print(f"   ⚠️  PyInstaller failed: {result.stderr[:200] if result.stderr else 'Unknown error'}")
            return None

    except FileNotFoundError:
        print("   ⚠️  PyInstaller not installed. Run: pip install pyinstaller")
        return None
    except Exception as e:
        print(f"   ⚠️  Bundling error: {e}")
        return None


class PythonAppGenerator:
    """Pure Python Electron app generator."""

    def __init__(self, workflow: dict, output_dir: Path):
        self.workflow = workflow
        self.output_dir = output_dir

    def generate(self) -> None:
        """Generate all app files."""
        self._create_dirs()
        self._write_package_json()
        self._write_main_js()
        self._write_index_html()
        self._write_renderer_js()
        self._write_styles_css()
        self._write_workflow_json()
        self._write_orchestrator()

    def refresh_runtime_main(self) -> None:
        """Refresh the generated main process while preserving installed app assets."""
        self._create_dirs()
        self._write_main_js()

    def _create_dirs(self) -> None:
        (self.output_dir / "src" / "main").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "src" / "renderer").mkdir(parents=True, exist_ok=True)

    def _write_package_json(self) -> None:
        name = (_as_text(self.workflow.get("name"), "app") or "app").lower()
        name = "".join(c if c.isalnum() else "-" for c in name).strip("-")
        name = name or "app"

        pkg = {
            "name": name,
            "version": "1.0.0",
            "description": (
                _as_text(self.workflow.get("description"), "Generated app")
                or "Generated app"
            ),
            "main": "src/main/index.js",
            "author": "Innervision",
            "scripts": {
                "start": "electron .",
                "build": "electron-builder",
                "build:mac": "electron-builder --mac",
                "build:win": "electron-builder --win"
            },
            "devDependencies": {
                "electron": "^28.0.0",
                "electron-builder": "^24.9.1"
            },
            "build": {
                # Use consistent appId so accessibility permissions persist across all generated apps
                "appId": "com.innervision.synth.app",
                "productName": "Synth App",
                "publish": None,  # Disable auto-update publishing
                "mac": {
                    "category": "public.app-category.business",
                    "target": ["dmg", "zip"]
                },
                "win": {"target": ["nsis", "portable"]},
                # Include orchestrator as extraResource so it's accessible outside ASAR
                "extraResources": [
                    {
                        "from": "orchestrator",
                        "to": "orchestrator",
                        "filter": ["**/*", "!build/**", "!*.spec"]
                    }
                ]
            }
        }

        (self.output_dir / "package.json").write_text(json.dumps(pkg, indent=2), encoding='utf-8')

    def _product_display_name(self) -> str:
        """Visible product title: prefer source_application over workflow catalog name."""
        return (
            _as_text(self.workflow.get("source_application"), "")
            or _as_text(self.workflow.get("name"), "App")
            or "App"
        )

    def _write_main_js(self) -> None:
        start_screen = self.workflow.get("start_screen_id") or \
                       (_screen_id(self.workflow["screens"][0]) if self.workflow.get("screens") else "screen_1")
        start_screen_js = _javascript_literal(_as_text(start_screen))
        window_title_js = _javascript_literal(self._product_display_name())

        code = f'''const {{ app, BrowserWindow, ipcMain }} = require('electron');
const {{ spawn }} = require('child_process');
const path = require('path');
const http = require('http');
const fs = require('fs');
const os = require('os');

const isWin = process.platform === 'win32';
let mainWindow;
let controlServer;
let orchestratorProcess = null;
let currentScreen = {start_screen_js};
const pendingResponses = new Map();
let responseId = 0;
// Cross-platform pause: on Windows, use a flag file since SIGSTOP/SIGCONT don't exist
let pauseFlagPath = null;
// Parse CLI args: supports both --flag value and --flag=value forms
function getArgValue(flag) {{
  for (let i = 0; i < process.argv.length; i++) {{
    if (process.argv[i] === flag && i + 1 < process.argv.length) return process.argv[i + 1];
    if (process.argv[i].startsWith(flag + '=')) return process.argv[i].slice(flag.length + 1);
  }}
  return '';
}}
function hasArg(flag) {{
  return app.commandLine.hasSwitch(flag.replace(/^--/, '')) || process.argv.includes(flag);
}}
const autoRun = hasArg('--auto-run');
const behaviorProfileArg = getArgValue('--behavior-profile').toLowerCase();
const behaviorProfile = ['off', 'normal', 'careful', 'deterministic'].includes(behaviorProfileArg)
  ? behaviorProfileArg
  : '';
const autoRunOptions = {{
  speed: parseFloat(getArgValue('--speed') || '1.0'),
  verify: (getArgValue('--playback-mode') || 'verified') !== 'deterministic',
  provider: getArgValue('--provider') || 'local',
  distractions: hasArg('--distractions'),
  distractionFreq: parseFloat(getArgValue('--distraction-freq') || '0.2'),
  cleanup: !hasArg('--no-cleanup'),
  loop: hasArg('--loop'),
  verifySampleRate: parseFloat(getArgValue('--verify-sample-rate') || '0.10'),
  geminiModel: getArgValue('--gemini-model') || 'gemini-3.5-flash-lite',
  behaviorProfile,
  behaviorSeed: getArgValue('--behavior-seed'),
  noTypos: hasArg('--no-typos'),
}};
let autoRunExitStarted = false;
function exitAutoRun(code) {{
  if (!autoRun || autoRunExitStarted) return;
  autoRunExitStarted = true;
  app.exit(Number.isInteger(code) ? code : 1);
}}
console.log('[Args]', process.argv.join(' '));
console.log('[auto-run]', autoRun, '[options]', JSON.stringify(autoRunOptions), '[output]', getArgValue('--output'));

// Safe IPC send - checks if window still exists
function safeSend(channel, ...args) {{
  if (mainWindow && !mainWindow.isDestroyed()) {{
    mainWindow.webContents.send(channel, ...args);
  }}
}}

function createWindow() {{
  mainWindow = new BrowserWindow({{
    width: 1920, height: 1080, minWidth: 960, minHeight: 640,
    autoHideMenuBar: true,
    webPreferences: {{ nodeIntegration: true, contextIsolation: false }},
    title: {window_title_js}
  }});
  mainWindow.loadFile(path.join(__dirname, '../renderer/index.html'));
  startControlServer();
  if (autoRun) {{
    mainWindow.webContents.on('did-finish-load', () => {{
      mainWindow.webContents.send('auto-start-playback', autoRunOptions);
    }});
  }}
}}

function startControlServer() {{
  controlServer = http.createServer(async (req, res) => {{
    res.setHeader('Content-Type', 'application/json');
    res.setHeader('Access-Control-Allow-Origin', '*');
    const url = new URL(req.url, 'http://localhost');

    if (req.method === 'GET' && url.pathname === '/status') {{
      res.end(JSON.stringify({{ screen: currentScreen, window: mainWindow?.getBounds(), ready: true }}));
      return;
    }}
    if (req.method === 'GET' && url.pathname === '/elements') {{
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ elements: {{}} }})); }}, 3000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('get-elements', id);
      return;
    }}
    if (req.method === 'GET' && url.pathname === '/screen-text') {{
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ screen: '', lines: [], elements: [] }})); }}, 2000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('get-screen-text', id);
      return;
    }}
    if (req.method === 'GET' && url.pathname === '/screenshot') {{
      try {{
        if (!mainWindow || mainWindow.isDestroyed()) throw new Error('window unavailable');
        const image = await mainWindow.webContents.capturePage();
        const png = image.toPNG();
        if (!png.length || png.length > 20 * 1024 * 1024) throw new Error('invalid capture size');
        res.setHeader('Content-Type', 'image/png');
        res.setHeader('Cache-Control', 'no-store');
        res.setHeader('Content-Length', String(png.length));
        res.end(png);
      }} catch (_) {{
        res.statusCode = 503;
        res.end(JSON.stringify({{ error: 'Screenshot unavailable' }}));
      }}
      return;
    }}
    if (req.method === 'POST' && url.pathname.startsWith('/navigate/')) {{
      currentScreen = url.pathname.replace('/navigate/', '');
      mainWindow.webContents.send('navigate', currentScreen);
      res.end(JSON.stringify({{ success: true, screen: currentScreen }}));
      return;
    }}
    if (req.method === 'POST' && url.pathname === '/focus-window') {{
      mainWindow.show(); mainWindow.focus();
      res.end(JSON.stringify({{ success: true }}));
      return;
    }}
    if (req.method === 'POST' && url.pathname === '/reset') {{
      currentScreen = {start_screen_js};
      mainWindow.webContents.send('navigate', currentScreen);
      res.end(JSON.stringify({{ success: true, screen: currentScreen }}));
      return;
    }}
    if (req.method === 'POST' && url.pathname.startsWith('/highlight/')) {{
      mainWindow.webContents.send('highlight-element', url.pathname.replace('/highlight/', ''));
      res.end(JSON.stringify({{ success: true }}));
      return;
    }}
    if (req.method === 'GET' && url.pathname === '/scroll-position') {{
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ error: 'timeout' }})); }}, 2000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('get-scroll-position', id);
      return;
    }}
    if (req.method === 'POST' && url.pathname.startsWith('/scroll-into-view/')) {{
      const elementId = decodeURIComponent(url.pathname.replace('/scroll-into-view/', ''));
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ ok: false, reason: 'timeout' }})); }}, 2000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('scroll-into-view', id, elementId);
      return;
    }}
    if (req.method === 'POST' && url.pathname.startsWith('/fill/')) {{
      const elementId = decodeURIComponent(url.pathname.replace('/fill/', ''));
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      let value = '';
      if (chunks.length) {{
        try {{
          const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          if (body && body.value !== undefined && body.value !== null) value = String(body.value);
        }} catch (_) {{
          value = '';
        }}
      }}
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ ok: false, reason: 'timeout' }})); }}, 2000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('fill-element', id, elementId, value);
      return;
    }}
    res.statusCode = 404;
    res.end(JSON.stringify({{ error: 'Not found' }}));
  }});
  controlServer.listen(9876, '127.0.0.1', () => console.log('🎮 Control server on http://127.0.0.1:9876'));
}}

ipcMain.on('elements-response', (event, id, elements) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(elements); }}
}});
ipcMain.on('screen-text-response', (event, id, data) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(data); }}
}});
ipcMain.on('scroll-position-response', (event, id, data) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(data); }}
}});
ipcMain.on('scroll-into-view-response', (event, id, data) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(data); }}
}});
ipcMain.on('fill-element-response', (event, id, data) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(data); }}
}});
ipcMain.on('screen-changed', (event, screenId) => {{ currentScreen = screenId; }});

// Orchestrator launch handler
ipcMain.handle('start-orchestrator', async (event, options = {{}}) => {{
  if (orchestratorProcess) {{
    return {{ success: false, error: 'Orchestrator already running' }};
  }}

  const speed = options.speed || 1.0;
  const verify = options.verify || false;
  const provider = options.provider || 'local';
  const distractions = options.distractions || false;
  const distractionFreq = options.distractionFreq || 0.2;
  const cleanup = options.cleanup !== false;  // Default true
  const loop = options.loop || false;
  const verifySampleRate = Number.isFinite(options.verifySampleRate) ? options.verifySampleRate : 0.10;
  const geminiModel = options.geminiModel || 'gemini-3.5-flash-lite';
  const requestedBehaviorProfile = String(options.behaviorProfile || '').toLowerCase();
  const behaviorProfile = ['off', 'normal', 'careful', 'deterministic'].includes(requestedBehaviorProfile)
    ? requestedBehaviorProfile
    : '';
  const behaviorSeed = options.behaviorSeed === undefined || options.behaviorSeed === null
    ? ''
    : String(options.behaviorSeed);
  const noTypos = options.noTypos === true;
  const os = require('os');

  // Get workflow - need to copy to temp because ASAR files can't be read by external processes
  const asarWorkflowPath = path.join(__dirname, '../renderer/workflow.json');
  const tempWorkflowPath = path.join(os.tmpdir(), 'synth-workflow-' + Date.now() + '.json');

  try {{
    const workflowContent = fs.readFileSync(asarWorkflowPath, 'utf8');
    fs.writeFileSync(tempWorkflowPath, workflowContent);
  }} catch (err) {{
    exitAutoRun(1);
    return {{ success: false, error: 'Cannot read workflow: ' + err.message }};
  }}

  // Find orchestrator - prefer the live worker-provided dir, then packaged/dev copies
  let orchestratorDir;
  let bundledExe;

  // Check if we're running in a packaged app (Resources folder exists)
  const resourcesPath = process.resourcesPath || path.join(__dirname, '../../..');
  const liveOrchDir = process.env.SYNTH_ORCHESTRATOR_DIR || '';
  const packagedOrchDir = path.join(resourcesPath, 'orchestrator');
  const devOrchDir = path.join(__dirname, '../../orchestrator');

  console.log('Looking for orchestrator in:', liveOrchDir || '(unset)', packagedOrchDir, 'or', devOrchDir);

  if (liveOrchDir && fs.existsSync(path.join(liveOrchDir, 'orchestrator_bundle.py'))) {{
    orchestratorDir = liveOrchDir;
  }} else if (fs.existsSync(packagedOrchDir)) {{
    orchestratorDir = packagedOrchDir;
  }} else {{
    orchestratorDir = devOrchDir;
  }}

  bundledExe = isWin
    ? path.join(orchestratorDir, 'orchestrator.exe')
    : path.join(orchestratorDir, 'orchestrator');

  console.log('Orchestrator executable:', bundledExe, 'exists:', fs.existsSync(bundledExe));

  // Setup cross-platform pause flag file path
  pauseFlagPath = path.join(os.tmpdir(), 'synth-pause-' + process.pid);
  // Clean up any stale pause flag
  try {{ fs.unlinkSync(pauseFlagPath); }} catch (e) {{}}

  let cmd, args;
  if (fs.existsSync(bundledExe)) {{
    // Make executable on macOS/Linux
    if (!isWin) {{
      try {{ fs.chmodSync(bundledExe, '755'); }} catch (e) {{}}
    }}
    cmd = bundledExe;
    args = ['--workflow', tempWorkflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
    if (behaviorProfile) args.push('--behavior-profile', behaviorProfile);
    if (behaviorSeed) args.push('--behavior-seed', behaviorSeed);
    if (noTypos) args.push('--no-typos');
    if (verify) {{
      args.push('--verify');
      args.push('--provider', provider);
      args.push('--gemini-model', geminiModel);
      args.push('--verify-sample-rate', String(verifySampleRate));
    }}
    if (distractions) {{
      args.push('--distractions');
      args.push('--distraction-freq', String(distractionFreq));
    }}
    if (cleanup) args.push('--cleanup');
    if (loop) args.push('--loop');
    // Pass pause flag path for cross-platform pause support
    args.push('--pause-flag', pauseFlagPath);
    const outputArg = getArgValue('--output');
    if (outputArg) {{
      args.push('--output', outputArg);
      args.push('--llm-usage-path', path.join(outputArg, 'llm-usage.jsonl'));
    }}
  }} else {{
    // Fall back to Python script
    const pythonScript = path.join(orchestratorDir, 'orchestrator_bundle.py');
    const pythonCmd = process.env.SYNTH_PYTHON_EXECUTABLE || (isWin ? 'python' : 'python3');
    cmd = pythonCmd;
    args = [pythonScript, '--workflow', tempWorkflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
    if (behaviorProfile) args.push('--behavior-profile', behaviorProfile);
    if (behaviorSeed) args.push('--behavior-seed', behaviorSeed);
    if (noTypos) args.push('--no-typos');
    if (verify) {{
      args.push('--verify');
      args.push('--provider', provider);
      args.push('--gemini-model', geminiModel);
      args.push('--verify-sample-rate', String(verifySampleRate));
    }}
    if (distractions) {{
      args.push('--distractions');
      args.push('--distraction-freq', String(distractionFreq));
    }}
    if (cleanup) args.push('--cleanup');
    if (loop) args.push('--loop');
    args.push('--pause-flag', pauseFlagPath);
    const outputArgPy = getArgValue('--output');
    if (outputArgPy) {{
      args.push('--output', outputArgPy);
      args.push('--llm-usage-path', path.join(outputArgPy, 'llm-usage.jsonl'));
    }}
  }}

  console.log('Starting orchestrator:', cmd, args.join(' '));

  // Platform-aware PATH extension
  const extraPath = isWin ? '' : ':/usr/local/bin:/opt/homebrew/bin';

  try {{
    const outputArg = getArgValue('--output');
    const childEnv = {{
      ...process.env,
      PATH: process.env.PATH + extraPath,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
      SYNTH_VLM_SAMPLE_RATE: String(verifySampleRate),
      SYNTH_GEMINI_MODEL: geminiModel,
    }};
    if (outputArg) {{
      childEnv.SYNTH_LLM_USAGE_PATH = path.join(outputArg, 'llm-usage.jsonl');
    }}
    orchestratorProcess = spawn(cmd, args, {{
      stdio: 'pipe',
      env: childEnv
    }});

    orchestratorProcess.stdout.on('data', (data) => {{
      console.log('[Orchestrator]', data.toString());
      safeSend('orchestrator-output', data.toString());
    }});

    orchestratorProcess.stderr.on('data', (data) => {{
      console.error('[Orchestrator ERR]', data.toString());
      safeSend('orchestrator-output', data.toString());
    }});

    orchestratorProcess.on('error', (err) => {{
      console.error('[Orchestrator spawn error]', err);
      safeSend('orchestrator-output', 'Spawn error: ' + err.message);
      safeSend('orchestrator-stopped', 1);
      orchestratorProcess = null;
      // Clean up temp file
      try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
      exitAutoRun(1);
    }});

    orchestratorProcess.on('close', (code) => {{
      console.log('[Orchestrator] exited with code', code);
      const exitCode = Number.isInteger(code) ? code : 1;
      orchestratorProcess = null;
      safeSend('orchestrator-stopped', exitCode);
      // Clean up temp file
      try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
      exitAutoRun(exitCode);
    }});

    return {{ success: true }};
  }} catch (err) {{
    console.error('[Orchestrator] Failed to start:', err);
    try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
    exitAutoRun(1);
    return {{ success: false, error: err.message }};
  }}
}});

ipcMain.handle('pause-orchestrator', async () => {{
  if (orchestratorProcess) {{
    try {{
      if (isWin) {{
        // Windows: create pause flag file (orchestrator polls for this)
        if (pauseFlagPath) fs.writeFileSync(pauseFlagPath, 'paused');
      }} else {{
        // Unix: send SIGSTOP to pause the process
        process.kill(orchestratorProcess.pid, 'SIGSTOP');
      }}
      return {{ success: true }};
    }} catch (e) {{
      return {{ success: false, error: e.message }};
    }}
  }}
  return {{ success: false, error: 'Not running' }};
}});

ipcMain.handle('resume-orchestrator', async () => {{
  if (orchestratorProcess) {{
    try {{
      if (isWin) {{
        // Windows: remove pause flag file
        if (pauseFlagPath) try {{ fs.unlinkSync(pauseFlagPath); }} catch (e) {{}}
      }} else {{
        // Unix: send SIGCONT to resume the process
        process.kill(orchestratorProcess.pid, 'SIGCONT');
      }}
      return {{ success: true }};
    }} catch (e) {{
      return {{ success: false, error: e.message }};
    }}
  }}
  return {{ success: false, error: 'Not running' }};
}});

ipcMain.handle('stop-orchestrator', async () => {{
  if (orchestratorProcess) {{
    // Resume first if paused (otherwise kill may not work on Unix)
    if (!isWin) {{
      try {{ process.kill(orchestratorProcess.pid, 'SIGCONT'); }} catch (e) {{}}
    }}
    orchestratorProcess.kill();
    orchestratorProcess = null;
    // Clean up pause flag
    if (pauseFlagPath) try {{ fs.unlinkSync(pauseFlagPath); }} catch (e) {{}}
    return {{ success: true }};
  }}
  return {{ success: false, error: 'Not running' }};
}});

app.whenReady().then(createWindow);
app.on('window-all-closed', () => {{
  if (orchestratorProcess) orchestratorProcess.kill();
  if (controlServer) controlServer.close();
  // Clean up pause flag on exit
  if (pauseFlagPath) try {{ fs.unlinkSync(pauseFlagPath); }} catch (e) {{}}
  if (process.platform !== 'darwin') app.quit();
}});
'''
        (self.output_dir / "src" / "main" / "index.js").write_text(code, encoding='utf-8')

    def _write_index_html(self) -> None:
        app_name = html.escape(self._product_display_name(), quote=True)
        catalog = self.workflow.get("catalog") if isinstance(self.workflow.get("catalog"), dict) else {}
        organization = _as_text((catalog or {}).get("organization"), "") or ""
        identity_context = html.escape(
            organization or "Enterprise workspace",
            quote=True,
        )
        document = f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'">
  <title>{app_name}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <a class="skip-link" href="#content-pane">Skip to main content</a>
  <div id="app">
    <div id="application-shell" class="app-shell" data-shell-mode="enterprise">
      <header id="top-bar" class="top-bar">
        <div id="application-identity" class="application-identity" aria-label="{app_name}">
          <span class="identity-mark" aria-hidden="true">IV</span>
          <span class="identity-copy">
            <strong id="application-name">{app_name}</strong>
            <span class="identity-context">{identity_context}</span>
          </span>
        </div>
        <div class="top-bar-controls" aria-label="Application status and user controls">
          <span id="application-status" class="status-control" role="status">
            <span class="status-dot" aria-hidden="true"></span>
            System online
          </span>
          <div class="user-control">
            <button id="user-menu-button" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="user-menu-popover">
              <span class="user-avatar" aria-hidden="true">OP</span>
              <span>Operator</span>
              <span aria-hidden="true">▾</span>
            </button>
            <div id="user-menu-popover" class="user-menu-popover" hidden>
              <strong>Operator</strong>
              <span>Standard access</span>
            </div>
          </div>
        </div>
      </header>
      <div class="shell-body">
        <aside id="sidebar" class="sidebar" aria-label="Primary navigation">
          <div class="sidebar-heading">Navigation</div>
          <nav id="sidebar-nav"></nav>
        </aside>
        <div class="workspace">
          <nav id="breadcrumbs" class="breadcrumbs" aria-label="Breadcrumb">
            <ol id="breadcrumb-list"></ol>
          </nav>
          <main id="content-pane" class="content-pane" tabindex="-1">
            <div id="screen-container" aria-live="polite"></div>
          </main>
        </div>
      </div>
    </div>
  </div>
  <div id="control-panel" aria-label="Playback controls">
    <button id="play-btn" title="Start automated playback">▶ Play</button>
    <button id="pause-btn" title="Pause/Resume playback" disabled>⏸ Pause</button>
    <button id="stop-btn" title="Stop and reset" disabled>■ Stop</button>
    <button id="reset-btn" title="Reset to first screen">↺ Reset</button>
    <label id="verify-label"><input type="checkbox" id="verify-cb"> 🔍 Verify</label>
    <label id="distract-label"><input type="checkbox" id="distract-cb"> 💭 Distractions</label>
    <select id="distract-freq" title="Distraction frequency">
      <option value="0.1">10%</option>
      <option value="0.2" selected>20%</option>
      <option value="0.3">30%</option>
      <option value="0.5">50%</option>
    </select>
    <select id="provider-select" title="VLM Provider">
      <option value="local">Local</option>
      <option value="gemini">Gemini</option>
    </select>
    <label id="cleanup-label"><input type="checkbox" id="cleanup-cb" checked> 🧹 Cleanup</label>
    <label id="loop-label"><input type="checkbox" id="loop-cb"> 🔄 Loop</label>
    <span id="status">Ready</span>
    <button id="toggle-logs" title="Toggle log panel">📋</button>
  </div>
  <div id="log-panel" class="hidden">
    <div id="log-header">
      <span>Orchestrator Logs</span>
      <button id="clear-logs">Clear</button>
    </div>
    <pre id="log-content"></pre>
  </div>
  <script src="renderer.js"></script>
</body>
</html>'''
        (self.output_dir / "src" / "renderer" / "index.html").write_text(
            document,
            encoding="utf-8",
        )

    def _write_renderer_js(self) -> None:
        screens_config = self._build_screens_config()
        navigation = self._build_navigation()
        start_screen = self.workflow.get("start_screen_id") or \
                       (_screen_id(self.workflow["screens"][0]) if self.workflow.get("screens") else "screen_1")
        screen_order = list(screens_config)
        application_name = self._product_display_name()

        code = (
            "const { ipcRenderer } = require('electron');\n\n"
            + r'''function ownDataRecord(data) {
  const record = Object.create(null);
  for (const [key, value] of Object.entries(data || {})) {
    Object.defineProperty(record, key, {
      configurable: false,
      enumerable: true,
      value,
      writable: false,
    });
  }
  return record;
}

function ownNestedDataRecord(data) {
  const nested = Object.create(null);
  for (const [key, value] of Object.entries(data || {})) {
    Object.defineProperty(nested, key, {
      configurable: false,
      enumerable: true,
      value: ownDataRecord(value),
      writable: false,
    });
  }
  return nested;
}

function ownValue(record, key) {
  return record && Object.hasOwn(record, key) ? record[key] : undefined;
}

'''
            + "const screensData = "
            + _javascript_json_parse(screens_config, indent=2)
            + ";\n"
            + "const navigationData = "
            + _javascript_json_parse(navigation, indent=2)
            + ";\n"
            + "const screenOrder = "
            + _javascript_json_parse(screen_order)
            + ";\n"
            + "const screens = ownDataRecord(screensData);\n"
            + "const navigation = ownNestedDataRecord(navigationData);\n"
            + "const startScreenId = "
            + _javascript_literal(_as_text(start_screen))
            + ";\n"
            + "const applicationName = "
            + _javascript_literal(application_name)
            + ";\n"
            + r'''
let currentScreenId = startScreenId;

const focusableSelector = [
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'button:not([disabled])',
  'a[href]',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

function toText(value, fallback = '') {
  return value === null || value === undefined ? fallback : String(value);
}

function escapeHtml(value) {
  return toText(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function escapeAttribute(value) {
  return escapeHtml(value).replace(/`/g, '&#96;');
}

function finiteNumber(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function elementAttributes(el, extra = '') {
  const id = toText(el.id);
  const tabIndex = Number.isInteger(el.tabIndex) ? el.tabIndex : 0;
  const tooltip = el.tooltip
    ? ` data-tooltip="${escapeAttribute(el.tooltip)}"`
    : '';
  const disabled = el.enabled === false ? ' disabled aria-disabled="true"' : '';
  const required = el.required === true ? ' required aria-required="true"' : '';
  return `id="${escapeAttribute(id)}" data-element-id="${escapeAttribute(id)}" data-element-type="${escapeAttribute(el.type)}" tabindex="${tabIndex}"${tooltip}${disabled}${required}${extra}`;
}

function elementLabel(el) {
  return toText(el.label ?? el.text ?? el.id, '');
}

function navigationTarget(elementId, declaredTarget = '') {
  const perScreen = ownValue(navigation, currentScreenId);
  const target = declaredTarget || ownValue(perScreen, toText(elementId));
  return target && Object.hasOwn(screens, target) ? target : null;
}

function renderElement(el) {
  const labelText = elementLabel(el);
  const label = escapeHtml(labelText);
  const placeholder = escapeAttribute(el.placeholder ?? labelText);
  const valueText = toText(el.value, '');
  const value = escapeAttribute(valueText);
  const attrs = elementAttributes(el);
  const labelFor = escapeAttribute(el.id);

  switch (el.type) {
    case 'text':
    case 'password':
    case 'email':
    case 'number':
    case 'date':
    case 'time':
      return `<div class="form-group"><label for="${labelFor}">${label}</label><input type="${el.type}" ${attrs} placeholder="${placeholder}" value="${value}"></div>`;
    case 'textarea':
      return `<div class="form-group"><label for="${labelFor}">${label}</label><textarea ${attrs} placeholder="${placeholder}">${escapeHtml(valueText)}</textarea></div>`;
    case 'select': {
      const options = Array.isArray(el.options) ? el.options : [];
      const optionMarkup = options.map((option) => {
        const optionText = toText(option);
        const selected = optionText === valueText ? ' selected' : '';
        return `<option value="${escapeAttribute(optionText)}"${selected}>${escapeHtml(optionText)}</option>`;
      }).join('');
      return `<div class="form-group"><label for="${labelFor}">${label}</label><select ${attrs}><option value="">Select...</option>${optionMarkup}</select></div>`;
    }
    case 'button':
      return `<div class="form-group button-group"><button type="button" ${elementAttributes(el, ' data-navigation-control="true"')} class="btn">${label}</button></div>`;
    case 'menu_item':
      return `<div class="form-group button-group"><button type="button" ${elementAttributes(el, ' data-navigation-control="true"')} class="btn navigation-button">${label}</button></div>`;
    case 'link':
      return `<div class="form-group link-group"><a href="#" ${elementAttributes(el, ' data-navigation-control="true"')} class="text-link">${label}</a></div>`;
    case 'tab':
      return `<div class="form-group tab-group"><button type="button" role="tab" aria-selected="${el.active === true ? 'true' : 'false'}" ${elementAttributes(el, ' data-navigation-control="true"')} class="tab-control${el.active === true ? ' active' : ''}">${label}</button></div>`;
    case 'checkbox':
    case 'toggle': {
      const checked = el.value === true || valueText.toLowerCase() === 'true' ? ' checked' : '';
      return `<div class="form-group choice-group"><input type="checkbox" ${elementAttributes(el, `${checked}${el.type === 'toggle' ? ' role="switch"' : ''}`)}><label for="${labelFor}">${label}</label></div>`;
    }
    case 'radio': {
      const checked = el.value === true || valueText.toLowerCase() === 'true' ? ' checked' : '';
      return `<div class="form-group choice-group"><input type="radio" ${elementAttributes(el, checked)}><label for="${labelFor}">${label}</label></div>`;
    }
    case 'slider':
    case 'range': {
      const min = finiteNumber(el.min, 0);
      const max = finiteNumber(el.max, 100);
      const current = finiteNumber(el.value, 50);
      const outputId = `${toText(el.id)}_value`;
      const extra = ` min="${min}" max="${max}" value="${current}" data-range-output="${escapeAttribute(outputId)}"`;
      return `<div class="form-group"><label for="${labelFor}">${label}: <output id="${escapeAttribute(outputId)}">${current}</output></label><input type="range" ${elementAttributes(el, extra)}></div>`;
    }
    case 'heading':
      return `<div class="form-group heading-group"><h2 ${attrs}>${label || escapeHtml(valueText)}</h2></div>`;
    case 'progress_bar': {
      const progress = Math.max(0, Math.min(100, finiteNumber(el.value, 0)));
      return `<div class="form-group"><label>${label}</label><div ${elementAttributes(el, ` role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${progress}"`)} class="progress-track"><span style="width: ${progress}%"></span></div></div>`;
    }
    case 'label':
      return `<div class="form-group readonly"><label>${label}</label><span ${attrs} class="display-value">${escapeHtml(valueText)}</span></div>`;
    case 'icon':
    case 'image':
      return `<div class="form-group visual-group"><span ${elementAttributes(el, ` role="img" aria-label="${escapeAttribute(labelText)}"`)} class="generated-visual">${label || escapeHtml(valueText)}</span></div>`;
    case 'table':
    case 'table_row':
    case 'table_cell':
      return `<div class="form-group data-group"><span ${elementAttributes(el, ` role="${el.type === 'table' ? 'table' : el.type === 'table_row' ? 'row' : 'cell'}"`)} class="display-value">${label || escapeHtml(valueText)}</span></div>`;
    case 'panel':
    case 'sidebar':
    case 'toolbar':
    case 'navigation':
    case 'modal':
      return `<div class="form-group generated-region"><section ${elementAttributes(el, ` aria-label="${escapeAttribute(labelText)}"`)}>${label || escapeHtml(valueText)}</section></div>`;
    default:
      return `<div class="form-group readonly"><label>${label}</label><span ${attrs} class="display-value">${escapeHtml(valueText)}</span></div>`;
  }
}

function renderSidebarElement(el) {
  const target = navigationTarget(el.id);
  const active = target === currentScreenId || el.active === true;
  const activeAttributes = active ? ' aria-current="page"' : '';
  const targetAttribute = target ? ` data-screen-target="${escapeAttribute(target)}"` : '';
  return `<button type="button" ${elementAttributes(el, ` data-navigation-control="true"${targetAttribute}${activeAttributes}`)} class="shell-nav-item${active ? ' active' : ''}"><span class="nav-item-marker" aria-hidden="true"></span><span>${escapeHtml(elementLabel(el))}</span></button>`;
}

function renderSidebar(screen) {
  const sidebarNav = document.getElementById('sidebar-nav');
  if (!sidebarNav) return;
  if (screen.minimalShell) {
    sidebarNav.replaceChildren();
    return;
  }

  const explicitItems = Array.isArray(screen.navigationElements)
    ? screen.navigationElements
    : [];
  if (explicitItems.length) {
    sidebarNav.innerHTML = explicitItems.map(renderSidebarElement).join('');
    return;
  }

  sidebarNav.innerHTML = screenOrder
    .filter((screenId) => {
      const candidate = ownValue(screens, screenId);
      return candidate && !candidate.minimalShell;
    })
    .map((screenId) => {
      const active = screenId === currentScreenId;
      const candidate = ownValue(screens, screenId);
      return `<button type="button" class="shell-nav-item synthetic-nav${active ? ' active' : ''}" data-screen-target="${escapeAttribute(screenId)}"${active ? ' aria-current="page"' : ''}><span class="nav-item-marker" aria-hidden="true"></span><span>${escapeHtml(candidate.title)}</span></button>`;
    })
    .join('');
}

function renderBreadcrumbs(screen) {
  const list = document.getElementById('breadcrumb-list');
  if (!list) return;
  if (screen.minimalShell) {
    list.replaceChildren();
    return;
  }
  list.innerHTML = `<li>${escapeHtml(applicationName)}</li><li aria-current="page">${escapeHtml(screen.title)}</li>`;
}

function renderContent(screen, screenId) {
  const container = document.getElementById('screen-container');
  if (!container) return;
  const elements = Array.isArray(screen.contentElements) ? screen.contentElements : [];
  const content = elements.length
    ? elements.map(renderElement).join('')
    : '<p class="empty-state">No workflow controls are configured for this view.</p>';
  const eyebrow = screen.minimalShell ? 'Secure access' : 'Workspace';
  container.innerHTML = `
    <section class="screen" data-screen-id="${escapeAttribute(screenId)}" aria-labelledby="screen-title">
      <div class="screen-heading">
        <div>
          <p class="screen-eyebrow">${eyebrow}</p>
          <h1 id="screen-title">${escapeHtml(screen.title)}</h1>
        </div>
        <span class="screen-id">${escapeHtml(screenId)}</span>
      </div>
      <form class="form" aria-label="${escapeAttribute(screen.title)}" onsubmit="return false;">${content}</form>
    </section>`;
}

function bindRangeControls() {
  document.querySelectorAll('#screen-container input[type="range"][data-range-output]').forEach((input) => {
    input.addEventListener('input', () => {
      const output = document.getElementById(input.dataset.rangeOutput);
      if (output) output.textContent = input.value;
    });
  });
}

function bindNavigationControls() {
  document.querySelectorAll('#sidebar-nav [data-navigation-control], #screen-container [data-navigation-control], #sidebar-nav [data-screen-target]').forEach((control) => {
    control.addEventListener('click', (event) => {
      if (control.tagName === 'A') event.preventDefault();
      const target = navigationTarget(
        control.dataset.elementId || '',
        control.dataset.screenTarget || '',
      );
      if (control.getAttribute('role') === 'tab') {
        document.querySelectorAll('#screen-container [role="tab"]').forEach((tab) => {
          tab.setAttribute('aria-selected', tab === control ? 'true' : 'false');
          tab.classList.toggle('active', tab === control);
        });
      }
      if (target && target !== currentScreenId) {
        control.classList.add('clicked');
        window.setTimeout(() => renderScreen(target), 160);
      }
    });
  });

  const tabs = Array.from(document.querySelectorAll('#screen-container [role="tab"]'));
  tabs.forEach((tab, index) => {
    tab.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      let nextIndex = index;
      if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
      if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
      if (event.key === 'Home') nextIndex = 0;
      if (event.key === 'End') nextIndex = tabs.length - 1;
      tabs[nextIndex]?.focus();
    });
  });
}

function renderScreen(screenId) {
  const normalizedScreenId = toText(screenId);
  const screen = ownValue(screens, normalizedScreenId);
  if (!screen) return;
  currentScreenId = normalizedScreenId;

  const shell = document.getElementById('application-shell');
  if (shell) {
    shell.dataset.shellMode = screen.minimalShell ? 'minimal' : 'enterprise';
    shell.classList.toggle('minimal-shell', screen.minimalShell);
  }
  document.title = `${applicationName} — ${toText(screen.title)}`;
  renderSidebar(screen);
  renderBreadcrumbs(screen);
  renderContent(screen, normalizedScreenId);
  bindRangeControls();
  bindNavigationControls();

  window.scrollTo(0, 0);
  ipcRenderer.send('screen-changed', normalizedScreenId);
  window.requestAnimationFrame(() => {
    const container = document.getElementById('screen-container');
    const first = container?.querySelector(focusableSelector);
    (first || document.getElementById('content-pane'))?.focus();
  });
}

function intersectRect(rect, clip) {
  if (!rect || !clip) return null;
  const left = Math.max(rect.left, clip.left);
  const top = Math.max(rect.top, clip.top);
  const right = Math.min(rect.right, clip.right);
  const bottom = Math.min(rect.bottom, clip.bottom);
  if (right <= left || bottom <= top) return null;
  return {
    left,
    top,
    right,
    bottom,
    width: right - left,
    height: bottom - top,
  };
}

function getAllElementBounds() {
  const cp = document.getElementById('control-panel');
  const cpTop = cp ? cp.getBoundingClientRect().top : window.innerHeight;
  const contentPane = document.getElementById('content-pane');
  const contentRect = contentPane ? contentPane.getBoundingClientRect() : null;
  const sidebar = document.getElementById('sidebar');
  const sidebarRect = sidebar ? sidebar.getBoundingClientRect() : null;
  const topBar = document.getElementById('top-bar');
  const topBarRect = topBar ? topBar.getBoundingClientRect() : null;
  const breadcrumbs = document.getElementById('breadcrumbs');
  const breadcrumbsRect = breadcrumbs ? breadcrumbs.getBoundingClientRect() : null;
  const vw = window.innerWidth;
  const viewportBottom = Math.min(window.innerHeight, cpTop);
  const viewportRect = {
    left: 0,
    top: 0,
    right: vw,
    bottom: viewportBottom,
  };
  const stickyChromeBottom = Math.max(
    0,
    topBarRect ? topBarRect.bottom : 0,
    breadcrumbsRect ? breadcrumbsRect.bottom : 0,
  );
  const contentVisibleRect = contentRect
    ? intersectRect(contentRect, {
      ...viewportRect,
      top: Math.max(viewportRect.top, stickyChromeBottom),
    })
    : viewportRect;
  const sidebarVisibleRect = sidebarRect
    ? intersectRect(sidebarRect, {
      ...viewportRect,
      top: Math.max(viewportRect.top, topBarRect ? topBarRect.bottom : 0),
    })
    : viewportRect;
  const elements = {};
  document.querySelectorAll('[data-element-id]').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    let clippingRect = viewportRect;
    if (contentPane?.contains(el)) clippingRect = contentVisibleRect;
    else if (sidebar?.contains(el)) clippingRect = sidebarVisibleRect;
    const clipped = intersectRect(r, clippingRect);
    if (!clipped) return;
    const fullArea = r.width * r.height;
    const visible = (clipped.width * clipped.height) / fullArea >= 0.5;
    if (!visible) return;
    elements[el.dataset.elementId] = {
      id: el.dataset.elementId,
      x: Math.round(clipped.left),
      y: Math.round(clipped.top),
      width: Math.round(clipped.width),
      height: Math.round(clipped.height),
      centerX: Math.round(clipped.left + clipped.width / 2),
      centerY: Math.round(clipped.top + clipped.height / 2),
      visible: true,
    };
  });
  const titleBarHeight = window.outerHeight - window.innerHeight;
  const contentBounds = contentVisibleRect ? {
    x: Math.round(contentVisibleRect.left),
    y: Math.round(contentVisibleRect.top),
    width: Math.round(contentVisibleRect.width),
    height: Math.round(contentVisibleRect.height),
  } : null;
  return {
    screen: currentScreenId,
    window: {
      x: window.screenX,
      y: window.screenY,
      titleBarHeight,
      innerWidth: window.innerWidth,
      innerHeight: window.innerHeight,
      controlPanelTop: cpTop,
      contentBounds,
    },
    elements,
  };
}

function getScreenText() {
  const lines = [];
  const elements = [];
  document.querySelectorAll('[data-element-id]').forEach((el) => {
    const rect = el.getBoundingClientRect();
    if (
      rect.bottom < 0
      || rect.top > window.innerHeight
      || rect.right < 0
      || rect.left > window.innerWidth
    ) return;
    const id = el.dataset.elementId;
    const formGroup = el.closest('.form-group');
    const labelEl = formGroup ? formGroup.querySelector('label') : null;
    const label = labelEl ? labelEl.textContent.trim() : '';
    const declaredType = (el.dataset.elementType || '').trim();
    let type = declaredType || 'text';
    let value = '';
    let placeholder = '';
    if (el.tagName === 'INPUT') {
      const inputType = el.type || 'text';
      type = declaredType || inputType;
      value = (el.value || '').trim();
      placeholder = (el.placeholder || '').trim();
      if (inputType === 'checkbox' || inputType === 'radio') {
        if (label) lines.push(label);
      } else if (inputType === 'password') {
        if (label) lines.push(label);
        if (!value && placeholder) lines.push(placeholder);
      } else {
        if (label) lines.push(label);
        if (value) lines.push(value);
        else if (placeholder) lines.push(placeholder);
      }
    } else if (el.tagName === 'SELECT') {
      type = declaredType || 'select';
      const option = el.options[el.selectedIndex];
      value = option ? option.text.trim() : '';
      if (label) lines.push(label);
      if (value) lines.push(value);
    } else if (el.tagName === 'BUTTON' || el.tagName === 'A') {
      type = declaredType || (el.tagName === 'A' ? 'link' : 'button');
      value = (el.textContent || '').trim();
      if (value) lines.push(value);
    } else {
      value = (el.textContent || el.value || '').trim();
      if (label) lines.push(label);
      if (value) lines.push(value);
    }
    elements.push({
      id,
      type,
      label: label || undefined,
      value: value || undefined,
      placeholder: placeholder || undefined,
    });
  });
  return { screen: currentScreenId, lines, elements };
}

ipcRenderer.on('get-elements', (event, id) => {
  ipcRenderer.send('elements-response', id, getAllElementBounds());
});
ipcRenderer.on('get-screen-text', (event, id) => {
  ipcRenderer.send('screen-text-response', id, getScreenText());
});
ipcRenderer.on('get-scroll-position', (event, id) => {
  const app = document.getElementById('app');
  const screen = app ? app.querySelector('.screen') : null;
  const activeEl = document.activeElement;
  ipcRenderer.send('scroll-position-response', id, {
    scrollY: window.scrollY,
    scrollX: window.scrollX,
    scrollHeight: document.body.scrollHeight,
    clientHeight: document.documentElement.clientHeight,
    innerHeight: window.innerHeight,
    bodyOverflow: window.getComputedStyle(document.body).overflow,
    htmlOverflow: window.getComputedStyle(document.documentElement).overflow,
    screenScrollHeight: screen ? screen.scrollHeight : null,
    screenClientHeight: screen ? screen.clientHeight : null,
    screenOverflow: screen ? window.getComputedStyle(screen).overflowY : null,
    activeElement: activeEl
      ? `${activeEl.tagName}#${activeEl.id || activeEl.dataset?.elementId || ''}`
      : null,
    scrollable: document.body.scrollHeight > document.documentElement.clientHeight,
  });
});
ipcRenderer.on('scroll-into-view', (event, id, elementId) => {
  const expectedId = toText(elementId);
  const el = Array.from(document.querySelectorAll('[data-element-id]'))
    .find((candidate) => candidate.dataset.elementId === expectedId);
  if (el) {
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
  }
  ipcRenderer.send('scroll-into-view-response', id, {
    ok: Boolean(el),
    found: Boolean(el),
    scrollY: window.scrollY,
  });
});
ipcRenderer.on('fill-element', (event, id, elementId, value) => {
  const expectedId = toText(elementId);
  const el = Array.from(document.querySelectorAll('[data-element-id]'))
    .find((candidate) => candidate.dataset.elementId === expectedId);
  if (!el) {
    ipcRenderer.send('fill-element-response', id, { ok: false, reason: 'missing' });
    return;
  }
  const next = value === undefined || value === null ? '' : String(value);
  if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') {
    el.focus();
    el.value = next;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    ipcRenderer.send('fill-element-response', id, { ok: true, value: el.value });
    return;
  }
  ipcRenderer.send('fill-element-response', id, { ok: false, reason: 'unsupported' });
});

let lastWheelTimestamp = 0;
document.addEventListener('wheel', (event) => {
  const now = Date.now();
  if (now - lastWheelTimestamp > 300) {
    console.log(`[wheel] deltaY=${event.deltaY} scrollY=${window.scrollY} scrollable=${document.body.scrollHeight > document.documentElement.clientHeight} active=${document.activeElement?.tagName}#${document.activeElement?.id || ''}`);
    lastWheelTimestamp = now;
  }
}, { passive: true });

ipcRenderer.on('navigate', (event, screenId) => renderScreen(screenId));
ipcRenderer.on('highlight-element', (event, elementId) => {
  const expectedId = toText(elementId);
  const element = Array.from(document.querySelectorAll('[data-element-id]'))
    .find((candidate) => candidate.dataset.elementId === expectedId);
  if (element) {
    element.classList.add('highlighted');
    window.setTimeout(() => element.classList.remove('highlighted'), 500);
  }
});

// Shell user control.
const userMenuButton = document.getElementById('user-menu-button');
const userMenuPopover = document.getElementById('user-menu-popover');
userMenuButton?.addEventListener('click', () => {
  const willOpen = userMenuPopover?.hidden !== false;
  if (userMenuPopover) userMenuPopover.hidden = !willOpen;
  userMenuButton.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
});
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || !userMenuPopover || userMenuPopover.hidden) return;
  userMenuPopover.hidden = true;
  userMenuButton?.setAttribute('aria-expanded', 'false');
  userMenuButton?.focus();
});

// Control panel.
const playBtn = document.getElementById('play-btn');
const pauseBtn = document.getElementById('pause-btn');
const stopBtn = document.getElementById('stop-btn');
const resetBtn = document.getElementById('reset-btn');
const statusEl = document.getElementById('status');
let isPaused = false;

playBtn?.addEventListener('click', async () => {
  playBtn.disabled = true;
  pauseBtn.disabled = false;
  stopBtn.disabled = false;
  isPaused = false;
  pauseBtn.textContent = '⏸ Pause';
  const verifyCb = document.getElementById('verify-cb');
  const distractCb = document.getElementById('distract-cb');
  const distractFreq = document.getElementById('distract-freq');
  const providerSelect = document.getElementById('provider-select');
  const cleanupCb = document.getElementById('cleanup-cb');
  const loopCb = document.getElementById('loop-cb');
  const verify = verifyCb ? verifyCb.checked : false;
  const distractions = distractCb ? distractCb.checked : false;
  const distractionFreq = distractFreq ? parseFloat(distractFreq.value) : 0.2;
  const provider = providerSelect ? providerSelect.value : 'local';
  const cleanup = cleanupCb ? cleanupCb.checked : true;
  const loop = loopCb ? loopCb.checked : false;
  let status = 'Running';
  if (verify) status += ' + Verify';
  if (distractions) status += ' + Distractions';
  statusEl.textContent = status + '...';
  statusEl.className = 'running';
  const result = await ipcRenderer.invoke('start-orchestrator', {
    speed: 0.8,
    verify,
    provider,
    distractions,
    distractionFreq,
    cleanup,
    loop,
  });
  if (!result.success) {
    statusEl.textContent = 'Error: ' + result.error;
    statusEl.className = 'error';
    playBtn.disabled = false;
    pauseBtn.disabled = true;
    stopBtn.disabled = true;
  }
});

pauseBtn?.addEventListener('click', async () => {
  if (isPaused) {
    await ipcRenderer.invoke('resume-orchestrator');
    isPaused = false;
    pauseBtn.textContent = '⏸ Pause';
    statusEl.textContent = 'Running...';
    statusEl.className = 'running';
  } else {
    await ipcRenderer.invoke('pause-orchestrator');
    isPaused = true;
    pauseBtn.textContent = '▶ Resume';
    statusEl.textContent = 'Paused';
    statusEl.className = 'paused';
  }
});

stopBtn?.addEventListener('click', async () => {
  await ipcRenderer.invoke('stop-orchestrator');
  statusEl.textContent = 'Stopped';
  statusEl.className = '';
  playBtn.disabled = false;
  pauseBtn.disabled = true;
  stopBtn.disabled = true;
  isPaused = false;
  pauseBtn.textContent = '⏸ Pause';
});

resetBtn?.addEventListener('click', () => renderScreen(startScreenId));

// Log panel.
const logPanel = document.getElementById('log-panel');
const logContent = document.getElementById('log-content');
const toggleLogsBtn = document.getElementById('toggle-logs');
const clearLogsBtn = document.getElementById('clear-logs');

toggleLogsBtn?.addEventListener('click', () => {
  logPanel?.classList.toggle('hidden');
  toggleLogsBtn.textContent = logPanel?.classList.contains('hidden') ? '📋' : '✕';
});
clearLogsBtn?.addEventListener('click', () => {
  if (logContent) logContent.textContent = '';
});

function appendLog(text) {
  if (logContent) {
    logContent.textContent += text;
    logContent.scrollTop = logContent.scrollHeight;
  }
}

ipcRenderer.on('auto-start-playback', async (event, options = {}) => {
  const verifyCb = document.getElementById('verify-cb');
  if (verifyCb) verifyCb.checked = options.verify !== false;
  if (playBtn) playBtn.disabled = true;
  if (pauseBtn) {
    pauseBtn.disabled = false;
    pauseBtn.textContent = '⏸ Pause';
  }
  if (stopBtn) stopBtn.disabled = false;
  isPaused = false;
  if (statusEl) {
    statusEl.textContent = options.verify === false
      ? 'Running deterministic...'
      : 'Running + Verify...';
    statusEl.className = 'running';
  }
  const result = await ipcRenderer.invoke('start-orchestrator', options);
  if (!result.success) {
    if (statusEl) {
      statusEl.textContent = 'Error: ' + result.error;
      statusEl.className = 'error';
    }
    if (playBtn) playBtn.disabled = false;
    if (pauseBtn) pauseBtn.disabled = true;
    if (stopBtn) stopBtn.disabled = true;
  }
});

ipcRenderer.on('orchestrator-output', (event, text) => {
  console.log('[Orchestrator]', text);
  appendLog(text);
  const lines = text.trim().split('\n');
  const lastLine = lines[lines.length - 1];
  if (lastLine && statusEl) statusEl.textContent = lastLine.substring(0, 50);
});
ipcRenderer.on('orchestrator-stopped', (event, code) => {
  const message = code === 0 ? '✅ Complete!' : '❌ Stopped (code ' + code + ')';
  statusEl.textContent = message;
  statusEl.className = code === 0 ? 'complete' : 'error';
  appendLog('\n' + message + '\n');
  playBtn.disabled = false;
  pauseBtn.disabled = true;
  stopBtn.disabled = true;
  isPaused = false;
  pauseBtn.textContent = '⏸ Pause';
});

document.addEventListener('DOMContentLoaded', () => renderScreen(currentScreenId));
'''
        )
        (self.output_dir / "src" / "renderer" / "renderer.js").write_text(code, encoding='utf-8')

    def _build_screens_config(self) -> dict:
        config = {}
        for screen in self.workflow.get("screens", []):
            elements = screen.get("elements") or self._default_elements(screen)
            sid = _screen_id(screen)
            minimal_shell = _is_login_screen(screen)
            rendered_elements = [
                {
                    "id": _element_id(element) or f"elem_{index}",
                    "type": self._map_type(_element_type(element)),
                    "label": (
                        element.get("label")
                        or element.get("text")
                        or element.get("placeholder")
                        or _humanize_label(_element_id(element))
                        or f"Field {index + 1}"
                    ),
                    "text": element.get("text"),
                    "placeholder": element.get("placeholder"),
                    "options": element.get("options"),
                    "value": element.get("value"),
                    "tooltip": element.get("tooltip"),
                    "min": element.get("min"),
                    "max": element.get("max"),
                    "enabled": element.get("enabled", True),
                    "required": element.get("required", False),
                    "active": element.get("active", element.get("selected", False)),
                    "tabIndex": 0,
                }
                for index, element in enumerate(elements)
            ]
            navigation_elements = (
                []
                if minimal_shell
                else [
                    element
                    for element in rendered_elements
                    if element["type"] == "menu_item"
                ]
            )
            content_elements = (
                rendered_elements
                if minimal_shell
                else [
                    element
                    for element in rendered_elements
                    if element["type"] != "menu_item"
                ]
            )
            config[sid] = {
                "title": _screen_name(screen),
                "minimalShell": minimal_shell,
                "navigationElements": navigation_elements,
                "contentElements": content_elements,
            }
        return config

    def _default_elements(self, screen: dict) -> list:
        name = (_screen_name(screen) or "").lower()
        if _is_login_screen(screen):
            return [
                {"id": "username", "type": "text", "label": "Username"},
                {"id": "password", "type": "password", "label": "Password"},
                {"id": "login-btn", "type": "button", "label": "Sign In"}
            ]
        elif "form" in name or "record" in name:
            return [
                {"id": "field1", "type": "text", "label": "Field 1"},
                {"id": "field2", "type": "text", "label": "Field 2"},
                {"id": "submit-btn", "type": "button", "label": "Submit"}
            ]
        else:
            return [{"id": "continue-btn", "type": "button", "label": "Continue"}]

    def _map_type(self, t: str) -> str:
        return {
            "text_input": "text",
            "password_input": "password",
            "dropdown": "select",
            "combobox": "select",
            "date_picker": "date",
            "time_picker": "time",
        }.get(t, t)

    def _build_navigation(self) -> dict:
        nav: dict[str, dict[str, str]] = {}
        screens = self.workflow.get("screens", [])
        screen_ids = [_screen_id(screen) for screen in screens]
        valid_screen_ids = set(screen_ids)

        for action in self.workflow.get("actions", []):
            screen_id = _as_text(action.get("screen_id"))
            element_id = _as_text(action.get("element_id") or action.get("target_element_id"))
            target = _as_text(
                action.get("target_screen_id") or action.get("next_screen_id")
            )
            if (
                screen_id in valid_screen_ids
                and element_id
                and target in valid_screen_ids
            ):
                nav.setdefault(screen_id, {})[element_id] = target

        navigable_screen_ids = [
            _screen_id(screen) for screen in screens if not _is_login_screen(screen)
        ]
        normalized_screens: dict[str, set[str]] = {}
        for screen in screens:
            screen_id = _screen_id(screen)
            for value in (screen_id, _screen_name(screen)):
                normalized = "".join(character for character in value.lower() if character.isalnum())
                if normalized:
                    normalized_screens.setdefault(normalized, set()).add(screen_id)

        for screen in screens:
            elements = screen.get("elements") or self._default_elements(screen)
            screen_id = _screen_id(screen)
            menu_index = 0
            for element_index, element in enumerate(elements):
                element_type = self._map_type(_element_type(element))
                if element_type not in {"button", "link", "tab", "menu_item"}:
                    continue
                element_id = _element_id(element) or f"elem_{element_index}"
                screen_navigation = nav.setdefault(screen_id, {})
                if element_id in screen_navigation:
                    if element_type == "menu_item":
                        menu_index += 1
                    continue

                declared_target = _as_text(
                    element.get("target_screen_id") or element.get("next_screen_id")
                )
                if declared_target in valid_screen_ids:
                    screen_navigation[element_id] = declared_target
                    if element_type == "menu_item":
                        menu_index += 1
                    continue

                label = _as_text(
                    element.get("label") or element.get("text") or element_id
                )
                normalized_label = "".join(
                    character for character in label.lower() if character.isalnum()
                )
                matching_screens = normalized_screens.get(normalized_label, set())
                matching_screen = (
                    next(iter(matching_screens)) if len(matching_screens) == 1 else ""
                )
                if matching_screen:
                    screen_navigation[element_id] = matching_screen
                elif element_type == "menu_item" and navigable_screen_ids:
                    screen_navigation[element_id] = navigable_screen_ids[
                        menu_index % len(navigable_screen_ids)
                    ]
                if element_type == "menu_item":
                    menu_index += 1
        return nav

    def _write_styles_css(self) -> None:
        style = _as_text(self.workflow.get("style")).lower()
        css = self._get_shared_element_css()
        css += self._get_style_css(style)
        css += self._get_control_panel_css()
        (self.output_dir / "src" / "renderer" / "styles.css").write_text(css, encoding='utf-8')

    def _get_shared_element_css(self) -> str:
        """Responsive shell and element CSS shared by every visual theme."""
        return '''
/* Generated Enterprise Application Shell */
:root {
  color-scheme: dark;
  --font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --bg: #111827;
  --surface: #182235;
  --surface-raised: #202c42;
  --topbar-bg: #141d2e;
  --topbar-text: #f8fafc;
  --sidebar-bg: #111a2a;
  --input-bg: #0d1625;
  --text: #e5e7eb;
  --text-muted: #9ca3af;
  --accent: #38bdf8;
  --accent-strong: #0ea5e9;
  --accent-contrast: #082f49;
  --border: #30405a;
  --success: #34d399;
  --danger: #f87171;
  --focus: #fbbf24;
  --shadow: 0 18px 45px rgba(0, 0, 0, 0.24);
  --radius: 10px;
  --sidebar-width: 264px;
  --topbar-height: 72px;
  --control-panel-height: 58px;
}

* { box-sizing: border-box; }
html {
  min-width: 320px;
  min-height: 100%;
  background: var(--bg);
  scroll-behavior: smooth;
}
body {
  min-height: 100vh;
  margin: 0;
  padding: 0 0 var(--control-panel-height);
  background: var(--bg);
  color: var(--text);
  font-family: var(--font-family);
  font-size: 14px;
  line-height: 1.45;
}
button, input, select, textarea { font: inherit; }
button, a, input, select, textarea { -webkit-tap-highlight-color: transparent; }
button { color: inherit; }
[hidden] { display: none !important; }

.skip-link {
  position: fixed;
  top: 8px;
  left: 8px;
  z-index: 12000;
  padding: 9px 13px;
  color: var(--accent-contrast);
  background: var(--focus);
  border-radius: 4px;
  transform: translateY(-150%);
}
.skip-link:focus { transform: translateY(0); }

#app { min-height: calc(100vh - var(--control-panel-height)); }
.app-shell {
  min-height: calc(100vh - var(--control-panel-height));
  background: var(--bg);
}
.top-bar {
  position: sticky;
  top: 0;
  z-index: 100;
  min-height: var(--topbar-height);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 12px 28px;
  color: var(--topbar-text);
  background: var(--topbar-bg);
  border-bottom: 1px solid var(--border);
}
.application-identity {
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 12px;
}
.identity-mark {
  width: 38px;
  height: 38px;
  flex: 0 0 38px;
  display: inline-grid;
  place-items: center;
  color: var(--accent-contrast);
  background: var(--accent);
  border: 1px solid color-mix(in srgb, var(--accent) 70%, white);
  border-radius: calc(var(--radius) * 0.75);
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.08em;
}
.identity-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
#application-name {
  overflow: hidden;
  font-size: 16px;
  line-height: 1.25;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.identity-context {
  color: color-mix(in srgb, var(--topbar-text) 65%, transparent);
  font-size: 11px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.top-bar-controls {
  display: flex;
  align-items: center;
  gap: 14px;
}
.status-control {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: color-mix(in srgb, var(--topbar-text) 78%, transparent);
  font-size: 12px;
  white-space: nowrap;
}
.status-dot {
  width: 8px;
  height: 8px;
  background: var(--success);
  border-radius: 999px;
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--success) 20%, transparent);
}
.user-control { position: relative; }
#user-menu-button {
  min-height: 40px;
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 5px 10px 5px 6px;
  color: var(--topbar-text);
  background: color-mix(in srgb, var(--topbar-text) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--topbar-text) 18%, transparent);
  border-radius: var(--radius);
  cursor: pointer;
}
.user-avatar {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  color: var(--accent-contrast);
  background: var(--accent);
  border-radius: calc(var(--radius) * 0.65);
  font-size: 10px;
  font-weight: 800;
}
.user-menu-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  z-index: 110;
  min-width: 190px;
  display: grid;
  gap: 4px;
  padding: 14px;
  color: var(--text);
  background: var(--surface-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
}
.user-menu-popover span { color: var(--text-muted); font-size: 12px; }

.shell-body {
  min-height: calc(100vh - var(--topbar-height) - var(--control-panel-height));
  display: grid;
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
}
.sidebar {
  position: sticky;
  top: var(--topbar-height);
  align-self: start;
  min-height: calc(100vh - var(--topbar-height) - var(--control-panel-height));
  max-height: calc(100vh - var(--topbar-height) - var(--control-panel-height));
  overflow-y: auto;
  padding: 22px 16px 32px;
  background: var(--sidebar-bg);
  border-right: 1px solid var(--border);
}
.sidebar-heading {
  padding: 0 10px 10px;
  color: var(--text-muted);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
#sidebar-nav { display: grid; gap: 5px; }
.shell-nav-item {
  width: 100%;
  min-height: 42px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  overflow: hidden;
  color: var(--text-muted);
  text-align: left;
  background: transparent;
  border: 1px solid transparent;
  border-radius: calc(var(--radius) * 0.75);
  cursor: pointer;
}
.shell-nav-item > span:last-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-item-marker {
  width: 5px;
  height: 18px;
  flex: 0 0 5px;
  background: transparent;
  border-radius: 999px;
}
.shell-nav-item:hover {
  color: var(--text);
  background: color-mix(in srgb, var(--accent) 8%, transparent);
  border-color: color-mix(in srgb, var(--accent) 25%, transparent);
}
.shell-nav-item.active {
  color: var(--text);
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  border-color: color-mix(in srgb, var(--accent) 35%, transparent);
  font-weight: 650;
}
.shell-nav-item.active .nav-item-marker { background: var(--accent); }

.workspace { min-width: 0; }
.breadcrumbs {
  position: sticky;
  top: var(--topbar-height);
  z-index: 80;
  min-height: 44px;
  display: flex;
  align-items: center;
  padding: 0 clamp(20px, 3vw, 48px);
  background: color-mix(in srgb, var(--surface) 94%, transparent);
  border-bottom: 1px solid var(--border);
}
.breadcrumbs ol {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 0;
  color: var(--text-muted);
  font-size: 12px;
  list-style: none;
}
.breadcrumbs li + li::before {
  content: "/";
  margin-right: 8px;
  color: color-mix(in srgb, var(--text-muted) 60%, transparent);
}
.breadcrumbs [aria-current="page"] { color: var(--text); font-weight: 600; }
.content-pane {
  min-height: calc(100vh - var(--topbar-height) - 44px - var(--control-panel-height));
  padding: clamp(22px, 3vw, 48px);
  outline: none;
}
.screen {
  width: min(100%, 1280px);
  margin: 0 auto;
}
.screen-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 22px;
}
.screen-eyebrow {
  margin: 0 0 4px;
  color: var(--accent);
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
.screen-heading h1 {
  margin: 0;
  color: var(--text);
  font-size: clamp(24px, 2vw, 34px);
  line-height: 1.18;
}
.screen-id {
  flex: 0 0 auto;
  padding: 5px 10px;
  color: var(--text-muted);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 999px;
  font-family: ui-monospace, "SFMono-Regular", Consolas, monospace;
  font-size: 11px;
}
.form {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px 24px;
  padding: clamp(20px, 2.5vw, 34px);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
}
.form-group {
  min-width: 0;
  margin: 0;
}
.form-group > label:first-child,
.form-group > div > label:first-child {
  display: block;
  margin: 0 0 7px;
  color: var(--text-muted);
  font-size: 12px;
  font-weight: 650;
}
input:not([type="checkbox"]):not([type="radio"]):not([type="range"]),
select,
textarea {
  width: 100%;
  min-height: 42px;
  padding: 9px 12px;
  color: var(--text);
  background: var(--input-bg);
  border: 1px solid var(--border);
  border-radius: calc(var(--radius) * 0.7);
}
textarea { min-height: 104px; resize: vertical; }
input::placeholder, textarea::placeholder {
  color: color-mix(in srgb, var(--text-muted) 75%, transparent);
}
.button-group { display: flex; align-items: flex-end; }
.btn {
  min-height: 42px;
  min-width: 132px;
  padding: 9px 18px;
  color: var(--accent-contrast);
  background: var(--accent);
  border: 1px solid var(--accent-strong);
  border-radius: calc(var(--radius) * 0.7);
  font-weight: 700;
  cursor: pointer;
}
.btn:hover { background: var(--accent-strong); }
.btn.clicked { transform: translateY(1px); }
.choice-group {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 42px;
}
.choice-group > label {
  margin: 0 !important;
  color: var(--text) !important;
  cursor: pointer;
}
.choice-group input { width: 18px; height: 18px; accent-color: var(--accent); }
.readonly { display: grid; gap: 7px; }
.display-value {
  min-height: 42px;
  display: flex;
  align-items: center;
  padding: 9px 12px;
  color: var(--text);
  background: color-mix(in srgb, var(--input-bg) 70%, transparent);
  border: 1px solid var(--border);
  border-radius: calc(var(--radius) * 0.7);
  overflow-wrap: anywhere;
}
.link-group { display: flex; align-items: center; min-height: 42px; }
.text-link { color: var(--accent); font-weight: 650; text-underline-offset: 3px; }
.tab-group { display: flex; align-items: end; }
.tab-control {
  min-height: 40px;
  padding: 8px 15px;
  color: var(--text-muted);
  background: transparent;
  border: 0;
  border-bottom: 2px solid var(--border);
  cursor: pointer;
}
.tab-control:hover, .tab-control.active, .tab-control[aria-selected="true"] {
  color: var(--text);
  border-bottom-color: var(--accent);
}
.heading-group { grid-column: 1 / -1; }
.heading-group h2 { margin: 4px 0; font-size: 18px; }
.progress-track {
  height: 14px;
  overflow: hidden;
  background: var(--input-bg);
  border: 1px solid var(--border);
  border-radius: 999px;
}
.progress-track span { height: 100%; display: block; background: var(--accent); }
.visual-group, .data-group, .generated-region { grid-column: 1 / -1; }
.generated-visual {
  min-height: 42px;
  display: inline-flex;
  align-items: center;
  color: var(--text);
}
.generated-region section {
  min-height: 48px;
  padding: 12px;
  background: color-mix(in srgb, var(--input-bg) 68%, transparent);
  border: 1px dashed var(--border);
  border-radius: calc(var(--radius) * 0.7);
}
.empty-state {
  grid-column: 1 / -1;
  margin: 0;
  padding: 24px;
  color: var(--text-muted);
  text-align: center;
}

/* Minimal shell for login and sign-in screens. */
.app-shell[data-shell-mode="minimal"] .top-bar {
  position: static;
  justify-content: center;
  padding-top: clamp(26px, 6vh, 70px);
  background: transparent;
  border-bottom: 0;
}
.app-shell[data-shell-mode="minimal"] .top-bar-controls,
.app-shell[data-shell-mode="minimal"] .sidebar,
.app-shell[data-shell-mode="minimal"] .breadcrumbs {
  display: none;
}
.app-shell[data-shell-mode="minimal"] .shell-body { display: block; }
.app-shell[data-shell-mode="minimal"] .content-pane {
  min-height: auto;
  display: grid;
  place-items: start center;
  padding-top: clamp(28px, 7vh, 84px);
}
.app-shell[data-shell-mode="minimal"] .screen { width: min(100%, 480px); }
.app-shell[data-shell-mode="minimal"] .screen-heading {
  justify-content: center;
  text-align: center;
}
.app-shell[data-shell-mode="minimal"] .screen-id { display: none; }
.app-shell[data-shell-mode="minimal"] .form {
  grid-template-columns: 1fr;
  padding: clamp(24px, 4vw, 40px);
}
.app-shell[data-shell-mode="minimal"] .button-group .btn { width: 100%; }

/* Tooltip on hover and keyboard focus. */
[data-tooltip] { position: relative; }
[data-tooltip]:hover::after,
[data-tooltip]:focus-visible::after {
  content: attr(data-tooltip);
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  background: #090d16;
  color: #fff;
  padding: 6px 12px;
  border-radius: 5px;
  font-size: 12px;
  white-space: nowrap;
  z-index: 999;
  pointer-events: none;
  box-shadow: 0 2px 8px rgba(0,0,0,0.3);
}
/* Slider / range input */
input[type="range"] {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 6px;
  border-radius: 3px;
  background: var(--border);
  outline: none;
  padding: 0;
  border: none;
}
input[type="range"]::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--accent);
  cursor: grab;
  box-shadow: 0 1px 4px rgba(0,0,0,0.3);
}
input[type="range"]::-webkit-slider-thumb:active { cursor: grabbing; }

:where(button, a, input, select, textarea, [tabindex]):focus-visible {
  outline: 3px solid var(--focus);
  outline-offset: 2px;
}
.highlighted { animation: element-highlight 0.5s ease-in-out; }
@keyframes element-highlight {
  50% { box-shadow: 0 0 0 5px color-mix(in srgb, var(--focus) 75%, transparent); }
}

@media (max-width: 960px) {
  :root { --topbar-height: 64px; }
  .top-bar { padding-inline: 18px; }
  .shell-body { grid-template-columns: 1fr; }
  .sidebar {
    position: static;
    min-height: auto;
    max-height: none;
    padding: 10px 14px;
    border-right: 0;
    border-bottom: 1px solid var(--border);
  }
  .sidebar-heading { display: none; }
  #sidebar-nav {
    display: flex;
    gap: 7px;
    overflow-x: auto;
    overscroll-behavior-inline: contain;
  }
  .shell-nav-item { width: auto; min-width: max-content; }
  .content-pane { min-height: auto; }
}

@media (max-width: 680px) {
  .identity-context, .status-control, #user-menu-button > span:nth-child(2) { display: none; }
  .top-bar { gap: 10px; }
  .content-pane { padding: 20px 14px 34px; }
  .breadcrumbs { padding-inline: 16px; }
  .screen-heading { align-items: flex-start; }
  .screen-id { max-width: 42%; overflow: hidden; text-overflow: ellipsis; }
  .form { grid-template-columns: 1fr; padding: 18px; }
  .heading-group, .visual-group, .data-group, .generated-region { grid-column: auto; }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    scroll-behavior: auto !important;
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
'''

    def _get_control_panel_css(self) -> str:
        """CSS for the playback control panel."""
        return '''
/* Control Panel */
#control-panel {
  position: fixed; bottom: 0; left: 0; right: 0;
  min-height: var(--control-panel-height);
  background: rgba(0,0,0,0.94); padding: 10px 18px;
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  border-top: 1px solid rgba(255,255,255,0.1);
  z-index: 9999;
}
#control-panel button {
  padding: 8px 16px; font-size: 13px; font-weight: 500;
  border: none; border-radius: 6px; cursor: pointer;
  transition: all 0.15s;
}
#play-btn { background: #22c55e; color: white; }
#play-btn:hover:not(:disabled) { background: #16a34a; }
#pause-btn { background: #f59e0b; color: white; }
#pause-btn:hover:not(:disabled) { background: #d97706; }
#stop-btn { background: #ef4444; color: white; }
#stop-btn:hover:not(:disabled) { background: #dc2626; }
#reset-btn { background: #3b82f6; color: white; }
#reset-btn:hover { background: #2563eb; }
#control-panel button:disabled { opacity: 0.5; cursor: not-allowed; }
#verify-label, #distract-label, #cleanup-label, #loop-label { font-size: 13px; color: #888; display: flex; align-items: center; gap: 4px; cursor: pointer; }
#verify-label:hover, #distract-label:hover, #cleanup-label:hover, #loop-label:hover { color: #fff; }
#verify-cb, #distract-cb, #cleanup-cb, #loop-cb { cursor: pointer; }
#provider-select, #distract-freq { padding: 4px 8px; font-size: 12px; background: #333; color: #fff; border: 1px solid #555; border-radius: 4px; cursor: pointer; }
#provider-select:hover, #distract-freq:hover { border-color: #888; }
#distract-freq { width: 60px; }
#status { margin-left: auto; font-size: 13px; color: #888; }
#status.running { color: #22c55e; }
#status.paused { color: #f59e0b; }
#status.complete { color: #22c55e; font-weight: bold; }
#status.error { color: #ef4444; }
#toggle-logs { background: #444; color: #fff; padding: 6px 10px !important; font-size: 12px !important; }
#toggle-logs:hover { background: #555; }

/* Log Panel */
#log-panel {
  position: fixed; bottom: var(--control-panel-height); left: 0; right: 0;
  height: 200px; background: rgba(0,0,0,0.95);
  border-top: 1px solid #333; z-index: 9998;
  display: flex; flex-direction: column;
}
#log-panel.hidden { display: none; }
#log-header {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 12px; background: #222; border-bottom: 1px solid #333;
  font-size: 12px; color: #888;
}
#log-header button { background: #333; color: #888; border: none; padding: 4px 8px; font-size: 11px; cursor: pointer; border-radius: 3px; }
#log-header button:hover { background: #444; color: #fff; }
#log-content {
  flex: 1; overflow-y: auto; padding: 10px 12px;
  font-family: 'Monaco', 'Consolas', monospace; font-size: 11px;
  color: #0f0; background: #111; margin: 0; white-space: pre-wrap; word-break: break-all;
}
@media (max-width: 900px) {
  #control-panel { gap: 7px; padding: 8px 10px; }
  #control-panel button { padding: 7px 10px; }
  #status { width: 100%; margin-left: 0; }
}
'''

    def _get_style_css(self, style: str) -> str:
        """Get coherent shell theme overrides from the workflow style preference."""

        modern_style = any(token in style for token in ("web", "modern", "saas"))
        if (
            "sap" in style
            or "2000" in style
            or ("enterprise" in style and not modern_style)
        ):
            return '''/* SAP Enterprise Shell */
:root {
  color-scheme: light;
  --font-family: "Segoe UI", Tahoma, sans-serif;
  --bg: #d7d5ce;
  --surface: #ece9df;
  --surface-raised: #f5f3eb;
  --topbar-bg: #003b77;
  --topbar-text: #ffffff;
  --sidebar-bg: #e4e1d8;
  --input-bg: #ffffff;
  --text: #111111;
  --text-muted: #4f4f4f;
  --accent: #0a6ed1;
  --accent-strong: #085caf;
  --accent-contrast: #ffffff;
  --border: #8b8b84;
  --success: #188918;
  --focus: #ffb300;
  --shadow: 0 4px 10px rgba(0, 0, 0, 0.16);
  --radius: 3px;
  --sidebar-width: 248px;
}
.top-bar { background: linear-gradient(180deg, #07569a, #003b77); }
.identity-mark { color: #003b77; background: #f7f5ed; border-color: #ffffff; }
.form { border: 2px groove #ffffff; }
.btn {
  color: #111111;
  background: #ece9df;
  border: 2px outset #ffffff;
}
.btn:hover { background: #f8f6ef; }
.btn:active, .btn.clicked { border-style: inset; }
.shell-nav-item.active { color: #ffffff; background: #0a6ed1; }
.shell-nav-item.active .nav-item-marker { background: #ffffff; }
input:not([type="checkbox"]):not([type="radio"]):not([type="range"]),
select,
textarea { border-style: inset; }
'''

        if (
            "win95" in style
            or "win 95" in style
            or "windows 95" in style
            or "win98" in style
            or "windows 98" in style
            or "90s" in style
        ):
            return '''/* Windows 95/98 Enterprise Shell */
:root {
  color-scheme: light;
  --font-family: "MS Sans Serif", Tahoma, sans-serif;
  --bg: #c0c0c0;
  --surface: #c0c0c0;
  --surface-raised: #c0c0c0;
  --topbar-bg: #000080;
  --topbar-text: #ffffff;
  --sidebar-bg: #c0c0c0;
  --input-bg: #ffffff;
  --text: #000000;
  --text-muted: #222222;
  --accent: #000080;
  --accent-strong: #000060;
  --accent-contrast: #ffffff;
  --border: #808080;
  --success: #008000;
  --focus: #ffff00;
  --shadow: 2px 2px 0 #000000;
  --radius: 0px;
  --sidebar-width: 244px;
}
body { font-size: 12px; }
.top-bar { background: linear-gradient(90deg, #000080, #1084d0); border: 2px outset #dfdfdf; }
.identity-mark, .user-avatar { border: 2px outset #dfdfdf; }
.sidebar, .breadcrumbs, .form { border: 2px outset #dfdfdf; }
.shell-nav-item, #user-menu-button { border: 2px outset #dfdfdf; }
.shell-nav-item:active, .shell-nav-item.clicked { border-style: inset; }
.btn {
  color: #000000;
  background: #c0c0c0;
  border: 2px outset #dfdfdf;
}
.btn:hover { background: #d4d4d4; }
.btn:active, .btn.clicked { border-style: inset; }
input:not([type="checkbox"]):not([type="radio"]):not([type="range"]),
select,
textarea { border: 2px inset #dfdfdf; }
'''

        if "dos" in style or "80s" in style or "terminal" in style:
            return '''/* DOS Terminal Enterprise Shell */
:root {
  color-scheme: dark;
  --font-family: "Courier New", "Lucida Console", monospace;
  --bg: #000080;
  --surface: #000080;
  --surface-raised: #000060;
  --topbar-bg: #00aaaa;
  --topbar-text: #000000;
  --sidebar-bg: #000060;
  --input-bg: #000080;
  --text: #ffffff;
  --text-muted: #aaaaaa;
  --accent: #00ffff;
  --accent-strong: #00aaaa;
  --accent-contrast: #000000;
  --border: #00aaaa;
  --success: #00ff00;
  --focus: #ffff00;
  --shadow: none;
  --radius: 0px;
  --sidebar-width: 270px;
}
body { font-size: 14px; }
.top-bar { color: #000000; }
.identity-mark { color: #00aaaa; background: #000000; border-color: #000000; }
.identity-context, .status-control { color: #000000; }
#user-menu-button { color: #000000; background: transparent; border-color: #000000; }
.form { border: 1px solid #00ffff; }
.screen-eyebrow, .form-group > label:first-child { color: #ffff00; }
.shell-nav-item.active { color: #000000; background: #00aaaa; }
.btn { color: #000000; background: #00aaaa; border-color: #00aaaa; }
.btn:hover { background: #00ffff; }
input:not([type="checkbox"]):not([type="radio"]):not([type="range"]),
select,
textarea {
  border: 0;
  border-bottom: 1px solid #00aaaa;
  border-radius: 0;
}
'''

        if modern_style:
            return '''/* Modern Web/SaaS Enterprise Shell */
:root {
  color-scheme: light;
  --font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --bg: #f3f6fa;
  --surface: #ffffff;
  --surface-raised: #ffffff;
  --topbar-bg: #ffffff;
  --topbar-text: #172033;
  --sidebar-bg: #f9fafc;
  --input-bg: #ffffff;
  --text: #172033;
  --text-muted: #64748b;
  --accent: #2563eb;
  --accent-strong: #1d4ed8;
  --accent-contrast: #ffffff;
  --border: #dbe2ea;
  --success: #16a34a;
  --focus: #f59e0b;
  --shadow: 0 14px 36px rgba(15, 23, 42, 0.08);
  --radius: 10px;
}
.top-bar { box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06); }
.identity-mark { box-shadow: 0 6px 14px rgba(37, 99, 235, 0.2); }
'''

        return '''/* Dark Enterprise Shell */
:root {
  color-scheme: dark;
  --font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --bg: #0f172a;
  --surface: #172033;
  --surface-raised: #202b40;
  --topbar-bg: #111a2c;
  --topbar-text: #f8fafc;
  --sidebar-bg: #0c1424;
  --input-bg: #0b1322;
  --text: #e5edf8;
  --text-muted: #94a3b8;
  --accent: #38bdf8;
  --accent-strong: #0ea5e9;
  --accent-contrast: #082f49;
  --border: #2b3a52;
  --success: #34d399;
  --focus: #fbbf24;
  --shadow: 0 18px 45px rgba(0, 0, 0, 0.3);
  --radius: 10px;
}
'''

    def _write_workflow_json(self) -> None:
        (self.output_dir / "src" / "renderer" / "workflow.json").write_text(
            json.dumps(self.workflow, indent=2), encoding='utf-8'
        )

    def _write_orchestrator(self) -> None:
        """Write orchestrator files for bundled playback with full verification."""
        orch_dir = self.output_dir / "orchestrator"
        orch_dir.mkdir(exist_ok=True)

        from analyzer.orchestrator.bundler import bundle
        bundle(orch_dir / "orchestrator_bundle.py")

        (orch_dir / "requirements.txt").write_text(
            "pyautogui>=0.9.54\npynput>=1.7.6\nhttpx>=0.25.0\n", encoding="utf-8"
        )

        readme = """# Orchestrator

Automated workflow playback using real mouse and keyboard control.

## Quick Start

```bash
# Install dependencies (first time)
pip install -r requirements.txt

# Run orchestrator (app must be running first)
python orchestrator_bundle.py --workflow ../src/renderer/workflow.json --speed 0.8
```

## Options
- `--speed 0.5` = slower, `--speed 2.0` = faster
- `--app-url http://localhost:9876` = default port
- `--behavior-profile off|normal|careful|deterministic` = input behavior
- `--behavior-seed 12345` = reproducible behavior seed override
- `--no-typos` = disable corrected typo simulation

## macOS Permissions
Grant Terminal accessibility permissions:
System Settings → Privacy & Security → Accessibility → Terminal ✓
"""
        (orch_dir / "README.md").write_text(readme, encoding='utf-8')

    # ---- REMOVED: 1,688-line orchestrator string literal ----
    # The orchestrator source now lives in analyzer/analyzer/orchestrator/ as
    # separate Python files.  The bundler concatenates them into a single
    # orchestrator_bundle.py at generation time.
    # ---------------------------------------------------------

    _ORCHESTRATOR_REMOVED = True  # marker for easy grep
