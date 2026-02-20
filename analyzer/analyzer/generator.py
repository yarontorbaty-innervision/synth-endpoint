"""
Electron app generator - Python interface.

Generates Electron apps from workflow definitions.
"""

from __future__ import annotations
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional


def _screen_id(screen: dict[str, Any]) -> str:
    """Canonical screen id: support both id and screen_id (SAP/enterprise schema)."""
    return screen.get("id") or screen.get("screen_id") or ""


def _screen_name(screen: dict[str, Any]) -> str:
    """Canonical screen name: support both name and screen_name."""
    return screen.get("name") or screen.get("screen_name") or _screen_id(screen)


def _element_id(e: dict[str, Any]) -> str:
    """Canonical element id: support both id and element_id (SAP/enterprise schema)."""
    return e.get("id") or e.get("element_id") or ""


def _element_type(e: dict[str, Any]) -> str:
    """Canonical element type: support both type and element_type."""
    return e.get("type") or e.get("element_type") or "text"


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



def find_npm() -> Optional[str]:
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
        print(f"📦 Installing dependencies...")
        result = subprocess.run(
            [npm_cmd, "install"],
            cwd=output_dir,
            capture_output=True,
            text=True,
            shell=is_win  # Required on Windows for .cmd files
        )
        if result.returncode != 0:
            print(f"⚠️  npm install failed: {result.stderr[:200] if result.stderr else 'Unknown error'}")
            raise FileNotFoundError(f"npm not found or install failed. Make sure Node.js is installed.")
    
    # Bundle orchestrator
    if bundle_orchestrator:
        print("🔧 Bundling orchestrator...")
        bundle_orchestrator_executable(output_dir / "orchestrator")
    
    print(f"✅ App generated: {output_dir}")
    return output_dir


def find_pyinstaller() -> Optional[str]:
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


def bundle_orchestrator_executable(orchestrator_dir: Path) -> Optional[Path]:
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
        
    def _create_dirs(self) -> None:
        (self.output_dir / "src" / "main").mkdir(parents=True, exist_ok=True)
        (self.output_dir / "src" / "renderer").mkdir(parents=True, exist_ok=True)
        
    def _write_package_json(self) -> None:
        name = self.workflow.get("name", "app").lower()
        name = "".join(c if c.isalnum() else "-" for c in name).strip("-")
        
        pkg = {
            "name": name,
            "version": "1.0.0",
            "description": self.workflow.get("description", "Generated app"),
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
        
    def _write_main_js(self) -> None:
        start_screen = self.workflow.get("start_screen_id") or \
                       (_screen_id(self.workflow["screens"][0]) if self.workflow.get("screens") else "screen_1")
        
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
let currentScreen = '{start_screen}';
const pendingResponses = new Map();
let responseId = 0;
// Cross-platform pause: on Windows, use a flag file since SIGSTOP/SIGCONT don't exist
let pauseFlagPath = null;

// Safe IPC send - checks if window still exists
function safeSend(channel, ...args) {{
  if (mainWindow && !mainWindow.isDestroyed()) {{
    mainWindow.webContents.send(channel, ...args);
  }}
}}

function createWindow() {{
  mainWindow = new BrowserWindow({{
    width: 1200, height: 800, x: 100, y: 100,
    webPreferences: {{ nodeIntegration: true, contextIsolation: false }},
    title: '{self.workflow.get("name", "App")}'
  }});
  mainWindow.loadFile(path.join(__dirname, '../renderer/index.html'));
  startControlServer();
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
      currentScreen = '{start_screen}';
      mainWindow.webContents.send('navigate', currentScreen);
      res.end(JSON.stringify({{ success: true, screen: currentScreen }}));
      return;
    }}
    if (req.method === 'POST' && url.pathname.startsWith('/highlight/')) {{
      mainWindow.webContents.send('highlight-element', url.pathname.replace('/highlight/', ''));
      res.end(JSON.stringify({{ success: true }}));
      return;
    }}
    res.statusCode = 404;
    res.end(JSON.stringify({{ error: 'Not found' }}));
  }});
  controlServer.listen(9876, () => console.log('🎮 Control server on http://localhost:9876'));
}}

ipcMain.on('elements-response', (event, id, elements) => {{
  const p = pendingResponses.get(id);
  if (p) {{ clearTimeout(p.timeout); pendingResponses.delete(id); p.resolve(elements); }}
}});
ipcMain.on('screen-text-response', (event, id, data) => {{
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
  const os = require('os');
  
  // Get workflow - need to copy to temp because ASAR files can't be read by external processes
  const asarWorkflowPath = path.join(__dirname, '../renderer/workflow.json');
  const tempWorkflowPath = path.join(os.tmpdir(), 'synth-workflow-' + Date.now() + '.json');
  
  try {{
    const workflowContent = fs.readFileSync(asarWorkflowPath, 'utf8');
    fs.writeFileSync(tempWorkflowPath, workflowContent);
  }} catch (err) {{
    return {{ success: false, error: 'Cannot read workflow: ' + err.message }};
  }}
  
  // Find orchestrator - check multiple locations for dev vs packaged
  let orchestratorDir;
  let bundledExe;
  
  // Check if we're running in a packaged app (Resources folder exists)
  const resourcesPath = process.resourcesPath || path.join(__dirname, '../../..');
  const packagedOrchDir = path.join(resourcesPath, 'orchestrator');
  const devOrchDir = path.join(__dirname, '../../orchestrator');
  
  console.log('Looking for orchestrator in:', packagedOrchDir, 'or', devOrchDir);
  
  if (fs.existsSync(packagedOrchDir)) {{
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
    if (verify) {{
      args.push('--verify');
      args.push('--provider', provider);
    }}
    if (distractions) {{
      args.push('--distractions');
      args.push('--distraction-freq', String(distractionFreq));
    }}
    if (cleanup) args.push('--cleanup');
    if (loop) args.push('--loop');
    // Pass pause flag path for cross-platform pause support
    args.push('--pause-flag', pauseFlagPath);
  }} else {{
    // Fall back to Python script
    const pythonScript = path.join(orchestratorDir, 'orchestrator_bundle.py');
    const pythonCmd = isWin ? 'python' : 'python3';
    cmd = pythonCmd;
    args = [pythonScript, '--workflow', tempWorkflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
    if (verify) {{
      args.push('--verify');
      args.push('--provider', provider);
    }}
    if (distractions) {{
      args.push('--distractions');
      args.push('--distraction-freq', String(distractionFreq));
    }}
    if (cleanup) args.push('--cleanup');
    if (loop) args.push('--loop');
    args.push('--pause-flag', pauseFlagPath);
  }}
  
  console.log('Starting orchestrator:', cmd, args.join(' '));
  
  // Platform-aware PATH extension
  const extraPath = isWin ? '' : ':/usr/local/bin:/opt/homebrew/bin';
  
  try {{
    orchestratorProcess = spawn(cmd, args, {{ 
      stdio: 'pipe',
      env: {{ ...process.env, PATH: process.env.PATH + extraPath }}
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
    }});
    
    orchestratorProcess.on('close', (code) => {{
      console.log('[Orchestrator] exited with code', code);
      orchestratorProcess = null;
      safeSend('orchestrator-stopped', code);
      // Clean up temp file
      try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
    }});
    
    return {{ success: true }};
  }} catch (err) {{
    console.error('[Orchestrator] Failed to start:', err);
    try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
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
        html = f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'">
  <title>{self.workflow.get("name", "App")}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <div id="app"></div>
  <div id="control-panel">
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
        (self.output_dir / "src" / "renderer" / "index.html").write_text(html, encoding='utf-8')
        
    def _write_renderer_js(self) -> None:
        screens_config = self._build_screens_config()
        navigation = self._build_navigation()
        start_screen = self.workflow.get("start_screen_id") or \
                       (_screen_id(self.workflow["screens"][0]) if self.workflow.get("screens") else "screen_1")
        
        code = f'''const {{ ipcRenderer }} = require('electron');

const screens = {json.dumps(screens_config, indent=2)};
const navigation = {json.dumps(navigation, indent=2)};
let currentScreenId = '{start_screen}';

function renderScreen(screenId) {{
  const screen = screens[screenId];
  if (!screen) return;
  currentScreenId = screenId;
  
  document.getElementById('app').innerHTML = `
    <div class="screen">
      <header><h1>${{screen.title}}</h1><span class="screen-id">${{screenId}}</span></header>
      <main><form class="form" onsubmit="return false;">${{screen.elements.map(renderElement).join('')}}</form></main>
    </div>`;
  
  document.querySelectorAll('button').forEach(btn => btn.addEventListener('click', () => {{
    const next = navigation[btn.id];
    if (next) {{ btn.classList.add('clicked'); setTimeout(() => renderScreen(next), 200); }}
  }}));
  
  window.scrollTo(0, 0);
  ipcRenderer.send('screen-changed', screenId);
  const first = document.querySelector('input, select, button');
  if (first) first.focus();
}}

function renderElement(el) {{
  const tt = el.tooltip ? ` data-tooltip="${{el.tooltip}}"` : (el.type === 'button' ? ` data-tooltip="Click to ${{el.label}}"` : '');
  const attrs = `id="${{el.id}}" data-element-id="${{el.id}}" tabindex="${{el.tabIndex || 0}}"${{tt}}`;
  switch (el.type) {{
    case 'text': case 'password': case 'email': case 'number': case 'date':
      return `<div class="form-group"><label>${{el.label}}</label><input type="${{el.type}}" ${{attrs}} placeholder="${{el.placeholder || el.label}}"/></div>`;
    case 'select':
      return `<div class="form-group"><label>${{el.label}}</label><select ${{attrs}}><option value="">Select...</option>${{(el.options||[]).map(o => `<option value="${{o}}">${{o}}</option>`).join('')}}</select></div>`;
    case 'button':
      return `<div class="form-group button-group"><button type="button" ${{attrs}} class="btn">${{el.label}}</button></div>`;
    case 'checkbox':
      return `<div class="form-group"><label>${{el.label}}</label><input type="checkbox" ${{attrs}} /></div>`;
    case 'slider': case 'range':
      return `<div class="form-group"><label>${{el.label}}: <span id="${{el.id}}_val">${{el.value || 50}}</span></label><input type="range" ${{attrs}} min="${{el.min || 0}}" max="${{el.max || 100}}" value="${{el.value || 50}}" oninput="document.getElementById('${{el.id}}_val').textContent=this.value" /></div>`;
    case 'label':
      return `<div class="form-group readonly"><label>${{el.label}}</label><span ${{attrs}} class="display-value">${{el.value || ''}}</span></div>`;
    default:
      return `<div class="form-group"><label>${{el.label}}</label><span ${{attrs}}>${{el.value || ''}}</span></div>`;
  }}
}}

function getAllElementBounds() {{
  const cp = document.getElementById('control-panel');
  const cpTop = cp ? cp.getBoundingClientRect().top : window.innerHeight;
  const vw = window.innerWidth;
  const elements = {{}};
  document.querySelectorAll('[data-element-id]').forEach(el => {{
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    const fullArea = r.width * r.height;
    // Clip rect to viewport (0,0)-(vw, cpTop)
    const cx = Math.max(0, r.left);
    const cy = Math.max(0, r.top);
    const cx2 = Math.min(vw, r.right);
    const cy2 = Math.min(cpTop, r.bottom);
    const clippedW = cx2 - cx;
    const clippedH = cy2 - cy;
    if (clippedW <= 0 || clippedH <= 0) return;
    const visible = (clippedW * clippedH) / fullArea >= 0.5;
    elements[el.dataset.elementId] = {{
      id: el.dataset.elementId,
      x: Math.round(cx), y: Math.round(cy),
      width: Math.round(clippedW), height: Math.round(clippedH),
      centerX: Math.round(cx + clippedW/2), centerY: Math.round(cy + clippedH/2),
      visible
    }};
  }});
  const titleBarHeight = window.outerHeight - window.innerHeight;
  return {{ screen: currentScreenId, window: {{ x: window.screenX, y: window.screenY, titleBarHeight, innerWidth: window.innerWidth, innerHeight: window.innerHeight }}, elements }};
}}

function getScreenText() {{
  const lines = [];
  const elements = [];
  document.querySelectorAll('[data-element-id]').forEach(el => {{
    const rect = el.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight || rect.right < 0 || rect.left > window.innerWidth) return;
    const id = el.dataset.elementId;
    const formGroup = el.closest('.form-group');
    const labelEl = formGroup ? formGroup.querySelector('label') : null;
    const label = labelEl ? labelEl.textContent.trim() : '';
    let type = 'text';
    let value = '';
    let placeholder = '';
    if (el.tagName === 'INPUT') {{
      type = el.type || 'text';
      value = (el.value || '').trim();
      placeholder = (el.placeholder || '').trim();
      if (type === 'checkbox') {{
        if (label) lines.push(label);
      }} else if (type === 'password') {{
        if (label) lines.push(label);
        if (!value && placeholder) lines.push(placeholder);
      }} else {{
        if (label) lines.push(label);
        if (value) lines.push(value);
        else if (placeholder) lines.push(placeholder);
      }}
    }} else if (el.tagName === 'SELECT') {{
      type = 'select';
      const opt = el.options[el.selectedIndex];
      value = opt ? opt.text.trim() : '';
      if (label) lines.push(label);
      if (value) lines.push(value);
    }} else if (el.tagName === 'BUTTON') {{
      type = 'button';
      value = (el.textContent || '').trim();
      if (value) lines.push(value);
    }} else {{
      value = (el.textContent || el.value || '').trim();
      if (label) lines.push(label);
      if (value) lines.push(value);
    }}
    elements.push({{ id, type, label: label || undefined, value: value || undefined, placeholder: placeholder || undefined }});
  }});
  return {{ screen: currentScreenId, lines, elements }};
}}

ipcRenderer.on('get-elements', (e, id) => ipcRenderer.send('elements-response', id, getAllElementBounds()));
ipcRenderer.on('get-screen-text', (e, id) => ipcRenderer.send('screen-text-response', id, getScreenText()));
ipcRenderer.on('navigate', (e, screenId) => renderScreen(screenId));
ipcRenderer.on('highlight-element', (e, elemId) => {{
  const el = document.querySelector(`[data-element-id="${{elemId}}"]`);
  if (el) {{ el.classList.add('highlighted'); setTimeout(() => el.classList.remove('highlighted'), 500); }}
}});

// Control panel
const playBtn = document.getElementById('play-btn');
const pauseBtn = document.getElementById('pause-btn');
const stopBtn = document.getElementById('stop-btn');
const resetBtn = document.getElementById('reset-btn');
const statusEl = document.getElementById('status');
let isPaused = false;

playBtn?.addEventListener('click', async () => {{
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
  const result = await ipcRenderer.invoke('start-orchestrator', {{ 
    speed: 0.8, verify, provider, distractions, distractionFreq, cleanup, loop 
  }});
  if (!result.success) {{
    statusEl.textContent = 'Error: ' + result.error;
    statusEl.className = 'error';
    playBtn.disabled = false;
    pauseBtn.disabled = true;
    stopBtn.disabled = true;
  }}
}});

pauseBtn?.addEventListener('click', async () => {{
  if (isPaused) {{
    // Resume
    await ipcRenderer.invoke('resume-orchestrator');
    isPaused = false;
    pauseBtn.textContent = '⏸ Pause';
    statusEl.textContent = 'Running...';
    statusEl.className = 'running';
  }} else {{
    // Pause
    await ipcRenderer.invoke('pause-orchestrator');
    isPaused = true;
    pauseBtn.textContent = '▶ Resume';
    statusEl.textContent = 'Paused';
    statusEl.className = 'paused';
  }}
}});

stopBtn?.addEventListener('click', async () => {{
  await ipcRenderer.invoke('stop-orchestrator');
  statusEl.textContent = 'Stopped';
  statusEl.className = '';
  playBtn.disabled = false;
  pauseBtn.disabled = true;
  stopBtn.disabled = true;
  isPaused = false;
  pauseBtn.textContent = '⏸ Pause';
}});

resetBtn?.addEventListener('click', () => renderScreen('{start_screen}'));

// Log panel
const logPanel = document.getElementById('log-panel');
const logContent = document.getElementById('log-content');
const toggleLogsBtn = document.getElementById('toggle-logs');
const clearLogsBtn = document.getElementById('clear-logs');

toggleLogsBtn?.addEventListener('click', () => {{
  logPanel?.classList.toggle('hidden');
  toggleLogsBtn.textContent = logPanel?.classList.contains('hidden') ? '📋' : '✕';
}});
clearLogsBtn?.addEventListener('click', () => {{
  if (logContent) logContent.textContent = '';
}});

function appendLog(text) {{
  if (logContent) {{
    logContent.textContent += text;
    logContent.scrollTop = logContent.scrollHeight;
  }}
}}

ipcRenderer.on('orchestrator-output', (e, text) => {{
  console.log('[Orchestrator]', text);
  appendLog(text);
  // Show last line in status
  const lines = text.trim().split('\\n');
  const lastLine = lines[lines.length - 1];
  if (lastLine && statusEl) {{
    statusEl.textContent = lastLine.substring(0, 50);
  }}
}});
ipcRenderer.on('orchestrator-stopped', (e, code) => {{
  const msg = code === 0 ? '✅ Complete!' : '❌ Stopped (code ' + code + ')';
  statusEl.textContent = msg;
  statusEl.className = code === 0 ? 'complete' : 'error';
  appendLog('\\n' + msg + '\\n');
  playBtn.disabled = false;
  pauseBtn.disabled = true;
  stopBtn.disabled = true;
  isPaused = false;
  pauseBtn.textContent = '⏸ Pause';
}});

document.addEventListener('DOMContentLoaded', () => renderScreen(currentScreenId));
'''
        (self.output_dir / "src" / "renderer" / "renderer.js").write_text(code, encoding='utf-8')
        
    def _build_screens_config(self) -> dict:
        config = {}
        for screen in self.workflow.get("screens", []):
            elements = screen.get("elements") or self._default_elements(screen)
            sid = _screen_id(screen)
            config[sid] = {
                "title": _screen_name(screen),
                "elements": [
                    {
                        "id": _element_id(e) or f"elem_{i}",
                        "type": self._map_type(_element_type(e)),
                        "label": e.get("label") or e.get("text") or e.get("placeholder") or _humanize_label(_element_id(e)) or f"Field {i+1}",
                        "placeholder": e.get("placeholder"),
                        "options": e.get("options"),
                        "value": e.get("value"),
                        "tooltip": e.get("tooltip"),
                        "min": e.get("min"),
                        "max": e.get("max"),
                        "tabIndex": i + 1
                    }
                    for i, e in enumerate(elements)
                ]
            }
        return config
    
    def _default_elements(self, screen: dict) -> list:
        name = (_screen_name(screen) or "").lower()
        if "login" in name:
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
        return {"text_input": "text", "password_input": "password", "dropdown": "select"}.get(t, t)
    
    def _build_navigation(self) -> dict:
        nav = {}
        screens = self.workflow.get("screens", [])
        for i, screen in enumerate(screens[:-1]):
            elements = screen.get("elements") or self._default_elements(screen)
            next_sid = _screen_id(screens[i + 1])
            for j, e in enumerate(elements):
                if _element_type(e) == "button":
                    eid = _element_id(e) or f"btn_{j}"
                    nav[eid] = next_sid
        return nav
        
    def _write_styles_css(self) -> None:
        style = self.workflow.get("style", "").lower()
        css = self._get_style_css(style)
        css += self._get_shared_element_css()
        css += self._get_control_panel_css()
        (self.output_dir / "src" / "renderer" / "styles.css").write_text(css, encoding='utf-8')

    def _get_shared_element_css(self) -> str:
        """CSS for tooltips and slider elements (shared across all styles)."""
        return '''
/* Tooltip on hover */
[data-tooltip] { position: relative; }
[data-tooltip]:hover::after {
  content: attr(data-tooltip);
  position: absolute;
  bottom: calc(100% + 6px);
  left: 50%;
  transform: translateX(-50%);
  background: #1e1e2e;
  color: #fff;
  padding: 6px 12px;
  border-radius: 6px;
  font-size: 13px;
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
  background: var(--border, #444);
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
  background: var(--accent, #e94560);
  cursor: grab;
  box-shadow: 0 1px 4px rgba(0,0,0,0.3);
}
input[type="range"]::-webkit-slider-thumb:active { cursor: grabbing; }
/* Read-only label display values */
.readonly { display: flex; align-items: baseline; gap: 8px; }
.display-value {
  display: inline-block;
  padding: 8px 12px;
  background: var(--input-bg, #0d1b2a);
  border: 1px solid var(--border, #1b3a5c);
  border-radius: 6px;
  font-weight: 600;
  color: var(--accent, #e94560);
  flex: 1;
}
'''
    
    def _get_control_panel_css(self) -> str:
        """CSS for the playback control panel."""
        return '''
/* Control Panel */
#control-panel {
  position: fixed; bottom: 0; left: 0; right: 0;
  background: rgba(0,0,0,0.9); padding: 12px 20px;
  display: flex; align-items: center; gap: 12px;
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
button:disabled { opacity: 0.5; cursor: not-allowed; }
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
  position: fixed; bottom: 52px; left: 0; right: 0;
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
'''
    
    def _get_style_css(self, style: str) -> str:
        """Get CSS based on workflow style preference."""
        
        if "sap" in style or "2000" in style or "enterprise" in style:
            # Classic SAP/Enterprise 2000s style
            return '''/* SAP Enterprise Style */
:root { --bg: #d4d0c8; --bg2: #ece9d8; --accent: #003399; --text: #000000; --text2: #333333; --input-bg: #ffffff; --border: #808080; --highlight: #316ac5; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: "Segoe UI", Tahoma, sans-serif; font-size: 11px; background: var(--bg); color: var(--text); min-height: 100vh; }
.screen { display: flex; flex-direction: column; min-height: 100vh; }
header { background: linear-gradient(180deg, #0054e3 0%, #003399 100%); padding: 4px 8px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #002266; }
header h1 { font-size: 12px; font-weight: bold; color: white; text-shadow: 1px 1px 1px rgba(0,0,0,0.3); }
.screen-id { font-size: 10px; color: #ccc; background: rgba(0,0,0,0.2); padding: 2px 8px; }
main { flex: 1; padding: 20px; background: var(--bg); display: flex; justify-content: center; align-items: flex-start; }
.form { background: var(--bg2); border: 2px groove #fff; padding: 12px; width: 100%; max-width: 500px; margin-top: 20px; }
.form-group { margin-bottom: 8px; display: flex; align-items: center; }
.form-group label { width: 140px; font-size: 11px; color: var(--text); text-align: right; padding-right: 8px; }
input, select, textarea { flex: 1; padding: 3px 4px; font-size: 11px; font-family: "Segoe UI", Tahoma, sans-serif; color: var(--text); background: var(--input-bg); border: 1px solid var(--border); border-style: inset; }
input:focus, select:focus { outline: 1px dotted var(--highlight); }
.button-group { margin-top: 12px; display: flex; justify-content: flex-end; gap: 4px; }
.btn { padding: 4px 16px; font-size: 11px; font-family: "Segoe UI", Tahoma, sans-serif; background: var(--bg2); color: var(--text); border: 2px outset #fff; cursor: pointer; min-width: 75px; }
.btn:hover { background: #e8e4d8; }
.btn:active, .btn.clicked { border-style: inset; }
.highlighted { background: var(--highlight) !important; color: white !important; }
'''
        
        elif "90" in style or "windows" in style and "95" in style or "98" in style:
            # Windows 95/98 style
            return '''/* Windows 95/98 Style */
:root { --bg: #c0c0c0; --bg2: #c0c0c0; --accent: #000080; --text: #000000; --text2: #000000; --input-bg: #ffffff; --border: #808080; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: "MS Sans Serif", Tahoma, sans-serif; font-size: 11px; background: var(--bg); color: var(--text); min-height: 100vh; }
.screen { display: flex; flex-direction: column; min-height: 100vh; border: 2px outset #dfdfdf; }
header { background: linear-gradient(90deg, #000080 0%, #1084d0 100%); padding: 3px 4px; display: flex; justify-content: space-between; align-items: center; }
header h1 { font-size: 11px; font-weight: bold; color: white; }
.screen-id { font-size: 9px; color: #ccc; }
main { flex: 1; padding: 20px; background: var(--bg); display: flex; justify-content: center; align-items: flex-start; }
.form { background: var(--bg2); border: 2px groove #dfdfdf; padding: 8px; width: 100%; max-width: 400px; margin-top: 20px; }
.form-group { margin-bottom: 6px; }
.form-group label { display: block; font-size: 11px; margin-bottom: 2px; }
input, select { width: 100%; padding: 2px; font-size: 11px; font-family: "MS Sans Serif", Tahoma; background: var(--input-bg); border: 2px inset #808080; }
input:focus, select:focus { outline: 1px dotted black; }
.button-group { margin-top: 10px; text-align: center; }
.btn { padding: 4px 12px; font-size: 11px; font-family: "MS Sans Serif", Tahoma; background: var(--bg); border: 2px outset #dfdfdf; cursor: pointer; min-width: 75px; }
.btn:active, .btn.clicked { border: 2px inset #808080; }
.highlighted { background: var(--accent) !important; color: white !important; }
'''
        
        elif "dos" in style or "80" in style or "terminal" in style:
            # DOS/80s terminal style
            return '''/* DOS Terminal Style */
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: "Courier New", "Lucida Console", monospace; font-size: 14px; background: #000080; color: #aaaaaa; min-height: 100vh; }
.screen { display: flex; flex-direction: column; min-height: 100vh; padding: 8px; }
header { background: #00aaaa; color: #000000; padding: 4px 8px; display: flex; justify-content: space-between; margin-bottom: 16px; }
header h1 { font-size: 14px; font-weight: normal; }
.screen-id { font-size: 12px; color: #000000; }
main { flex: 1; display: flex; justify-content: center; align-items: flex-start; padding-top: 20px; }
.form { width: 100%; max-width: 600px; }
.form-group { margin-bottom: 8px; display: flex; }
.form-group label { width: 200px; color: #ffff00; }
input, select { flex: 1; padding: 0; font-size: 14px; font-family: "Courier New", monospace; color: #ffffff; background: #000080; border: none; border-bottom: 1px solid #555555; outline: none; }
input:focus, select:focus { border-bottom-color: #00ffff; color: #00ffff; }
select { background: #000080; }
select option { background: #000080; color: #ffffff; }
.button-group { margin-top: 16px; }
.btn { padding: 4px 16px; font-size: 14px; font-family: "Courier New", monospace; background: #00aaaa; color: #000000; border: none; cursor: pointer; }
.btn:hover { background: #00ffff; }
.btn.clicked { background: #005555; }
.highlighted { background: #ffff00 !important; color: #000000 !important; }
'''
        
        elif "web" in style or "modern" in style or "saas" in style:
            # Modern web/SaaS style
            return '''/* Modern Web/SaaS Style */
:root { --bg: #f8fafc; --bg2: #ffffff; --accent: #3b82f6; --text: #1e293b; --text2: #64748b; --input-bg: #ffffff; --border: #e2e8f0; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: "Inter", -apple-system, sans-serif; font-size: 14px; background: var(--bg); color: var(--text); min-height: 100vh; }
.screen { display: flex; flex-direction: column; min-height: 100vh; }
header { background: var(--bg2); padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
header h1 { font-size: 18px; font-weight: 600; color: var(--text); }
.screen-id { font-size: 12px; color: var(--text2); background: var(--bg); padding: 4px 12px; border-radius: 16px; }
main { flex: 1; padding: 32px; display: flex; justify-content: center; align-items: flex-start; }
.form { width: 100%; max-width: 420px; background: var(--bg2); padding: 32px; border-radius: 12px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1); }
.form-group { margin-bottom: 20px; }
.form-group label { display: block; font-size: 13px; font-weight: 500; color: var(--text2); margin-bottom: 6px; }
input, select { width: 100%; padding: 10px 14px; font-size: 14px; color: var(--text); background: var(--input-bg); border: 1px solid var(--border); border-radius: 8px; transition: all 0.15s; }
input:focus, select:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px rgba(59,130,246,0.1); }
.button-group { margin-top: 24px; }
.btn { width: 100%; padding: 12px 20px; font-size: 14px; font-weight: 500; background: var(--accent); color: white; border: none; border-radius: 8px; cursor: pointer; transition: all 0.15s; }
.btn:hover { background: #2563eb; }
.btn.clicked { transform: scale(0.98); }
.highlighted { box-shadow: 0 0 0 3px var(--accent) !important; }
'''
        
        else:
            # Default dark modern style
            return ''':root { --bg: #1a1a2e; --bg2: #16213e; --accent: #e94560; --text: #eaeaea; --text2: #a0a0a0; --input-bg: #0d1b2a; --border: #1b3a5c; }
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, sans-serif; background: var(--bg); color: var(--text); min-height: 100vh; }
.screen { display: flex; flex-direction: column; min-height: 100vh; animation: fadeIn 0.3s; }
@keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
header { background: var(--bg2); padding: 20px 30px; display: flex; justify-content: space-between; border-bottom: 1px solid var(--border); }
header h1 { font-size: 1.4rem; }
.screen-id { font-size: 0.75rem; color: var(--text2); background: var(--bg); padding: 4px 12px; border-radius: 12px; }
main { flex: 1; padding: 40px; display: flex; justify-content: center; }
.form { width: 100%; max-width: 450px; background: var(--bg2); padding: 30px; border-radius: 12px; border: 1px solid var(--border); }
.form-group { margin-bottom: 20px; }
.form-group label { display: block; font-size: 0.875rem; color: var(--text2); margin-bottom: 8px; }
input, select, textarea { width: 100%; padding: 12px 16px; font-size: 1rem; color: var(--text); background: var(--input-bg); border: 2px solid var(--border); border-radius: 8px; outline: none; }
input:focus, select:focus { border-color: var(--accent); }
.button-group { margin-top: 25px; }
.btn { width: 100%; padding: 14px; font-size: 1rem; font-weight: 600; background: var(--accent); color: white; border: none; border-radius: 8px; cursor: pointer; }
.btn:hover { background: #ff6b6b; }
.btn.clicked { transform: scale(0.98); }
.highlighted { animation: highlight 0.5s; }
@keyframes highlight { 50% { box-shadow: 0 0 20px var(--accent); } }
'''
        
    def _write_workflow_json(self) -> None:
        (self.output_dir / "src" / "renderer" / "workflow.json").write_text(
            json.dumps(self.workflow, indent=2), encoding='utf-8'
        )
    
    def _write_orchestrator(self) -> None:
        """Write orchestrator files for bundled playback with full verification."""
        orch_dir = self.output_dir / "orchestrator"
        orch_dir.mkdir(exist_ok=True)
        
        # Write the main orchestrator script with VLM verification and recovery
        orchestrator_code = '''#!/usr/bin/env python3
"""
Synth Endpoint Orchestrator - Self-healing workflow playback
Features: VLM verification, intelligent recovery, audit reports
Cross-platform: macOS and Windows

Requirements: pip install pyautogui pynput httpx pillow
"""

import argparse
import asyncio
import base64
import io
import json
import os
import sys
import time
import platform
from datetime import datetime
from typing import Optional

# Fix Windows console encoding for emoji/unicode output
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

IS_WIN = platform.system() == 'Windows'
IS_MAC = platform.system() == 'Darwin'
MOD_KEY = 'ctrl' if IS_WIN else 'command'  # Platform modifier key

import httpx

# Check dependencies
try:
    import pyautogui
    from pynput.keyboard import Key, Controller as KeyboardController
    from PIL import Image
except ImportError as e:
    print(f"ERROR: {e.name} not installed. Run: pip install pyautogui pynput httpx pillow")
    sys.exit(1)


def _screen_id(screen):
    """Canonical screen id: support both id and screen_id (SAP/enterprise schema)."""
    return screen.get("id") or screen.get("screen_id") or ""


def _screen_name(screen):
    """Canonical screen name: support both name and screen_name."""
    return screen.get("name") or screen.get("screen_name") or _screen_id(screen)


# =============================================================================
# Cross-Platform Pause Support
# =============================================================================
_pause_flag_path = None

def set_pause_flag_path(path: str):
    """Set the path for the pause flag file (used on Windows)."""
    global _pause_flag_path
    _pause_flag_path = path

async def check_pause():
    """Check if paused via flag file and wait until resumed."""
    if not _pause_flag_path:
        return
    while os.path.exists(_pause_flag_path):
        await asyncio.sleep(0.5)


# =============================================================================
# Recovery Actions
# =============================================================================
class Recovery:
    FOCUS_WINDOW = "focus_window"
    DISMISS_DIALOG = "dismiss_dialog"
    PRESS_ESCAPE = "press_escape"
    PRESS_ENTER = "press_enter"
    SCROLL_DOWN = "scroll_down"
    SCROLL_UP = "scroll_up"
    WAIT = "wait"
    RETRY = "retry"
    SKIP = "skip"


# =============================================================================
# OS Controller
# =============================================================================
class OSController:
    def __init__(self, speed: float = 1.0):
        self.speed = speed
        self.keyboard = KeyboardController()
        pyautogui.FAILSAFE = False  # Disable fail-safe for headless/RDP environments
        pyautogui.PAUSE = 0.05
        # Cache screen size for coordinate clamping
        self._screen_w, self._screen_h = pyautogui.size()
    
    def _clamp(self, x: int, y: int) -> tuple:
        """Clamp coordinates to valid screen bounds (handles RDP negative coords)."""
        x = max(0, min(x, self._screen_w - 1))
        y = max(0, min(y, self._screen_h - 1))
        return x, y
    
    def move_to(self, x: int, y: int, duration: float = 0.5):
        x, y = self._clamp(x, y)
        pyautogui.moveTo(x, y, duration=duration / self.speed)
    
    def click(self, x: int = None, y: int = None):
        if x and y:
            x, y = self._clamp(x, y)
            pyautogui.click(x, y)
        else:
            pyautogui.click()
    
    def type_text(self, text: str, interval: float = 0.05):
        pyautogui.typewrite(text, interval=interval / self.speed)
    
    def press_key(self, key: str):
        key_map = {'tab': Key.tab, 'enter': Key.enter, 'escape': Key.esc}
        k = key_map.get(key.lower(), key)
        self.keyboard.press(k)
        self.keyboard.release(k)

    def mouse_down(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.mouseDown()

    def mouse_up(self, x: int = None, y: int = None):
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.mouseUp()


# =============================================================================
# VLM Verifier
# =============================================================================
class VLMVerifier:
    def __init__(self, provider: str = "local", api_key: str = None):
        self.provider = provider
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.client = httpx.AsyncClient(timeout=30.0)
        self.ollama_url = "http://localhost:11434"
    
    async def verify(self, screenshot, action_desc: str, expected: str):
        """Verify action via VLM, returns (success, confidence, recovery_action)."""
        prompt = f"""Analyze this screenshot to verify a UI action.

ACTION: {action_desc}
EXPECTED: {expected}

Respond with JSON only:
{{"success": true/false, "confidence": 0.0-1.0, "observation": "...", "error_detected": false, "recovery_action": null}}

If failed, suggest recovery_action: focus_window, dismiss_dialog, press_escape, scroll_down, wait, retry, skip"""

        try:
            if self.provider == "gemini" and self.api_key:
                response = await self._call_gemini(screenshot, prompt)
            else:
                response = await self._call_ollama(screenshot, prompt)
            
            return self._parse_response(response)
        except Exception as e:
            print(f"   ⚠️  VLM error: {e}")
            return True, 0.5, None  # Assume success on error
    
    async def _call_ollama(self, screenshot, prompt: str) -> str:
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64 = base64.b64encode(buf.getvalue()).decode()
        
        resp = await self.client.post(
            f"{self.ollama_url}/api/generate",
            json={"model": "moondream", "prompt": prompt, "images": [img_b64], "stream": False}
        )
        return resp.json().get("response", "")
    
    async def _call_gemini(self, screenshot, prompt: str) -> str:
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64 = base64.b64encode(buf.getvalue()).decode()
        
        resp = await self.client.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
            headers={"X-goog-api-key": self.api_key},
            json={"contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": img_b64}}]}]}
        )
        data = resp.json()
        return data["candidates"][0]["content"]["parts"][0]["text"]
    
    def _parse_response(self, response: str):
        try:
            response = response.strip()
            if response.startswith("```"):
                response = "\\n".join(response.split("\\n")[1:-1])
            data = json.loads(response)
            return data.get("success", True), data.get("confidence", 0.5), data.get("recovery_action")
        except:
            return "success" in response.lower(), 0.5, None
    
    async def generate_distractions(self, workflow_desc: str, count: int = 5) -> list:
        """Use LLM to generate contextual distractions based on workflow."""
        prompt = f"""Generate {count} realistic workplace distractions for someone doing: {workflow_desc}

Return JSON array of distractions. Each should have:
- type: browser, pdf, email, calculator, notes, finder
- action: what to do (e.g., "check exchange rate", "look up invoice")
- url: for browser type, a realistic URL
- duration: seconds (5-30)

Example:
[{{"type": "browser", "action": "check exchange rate", "url": "https://xe.com", "duration": 10}}]

Return ONLY the JSON array, no explanation."""

        try:
            if self.provider == "gemini" and self.api_key:
                resp = await self.client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                    headers={"X-goog-api-key": self.api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}]}
                )
                response = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            else:
                resp = await self.client.post(
                    f"{self.ollama_url}/api/generate",
                    json={"model": "moondream", "prompt": prompt, "stream": False}
                )
                response = resp.json().get("response", "[]")
            
            response = response.strip()
            if response.startswith("```"):
                response = "\\n".join(response.split("\\n")[1:-1])
            return json.loads(response)
        except Exception as e:
            print(f"   ⚠️  LLM distraction generation failed: {e}")
            return []


# =============================================================================
# Distraction Agent
# =============================================================================
class DistractionAgent:
    """Generates realistic workplace distractions to simulate real user behavior."""
    
    # Predefined distraction templates
    TEMPLATES = {
        "browser": [
            {"action": "check weather", "url": "https://weather.com", "duration": 8},
            {"action": "quick search", "url": "https://google.com", "duration": 12},
            {"action": "check news", "url": "https://news.ycombinator.com", "duration": 15},
            {"action": "look up information", "url": "https://wikipedia.org", "duration": 10},
            {"action": "check stock price", "url": "https://finance.yahoo.com", "duration": 8},
        ],
        "pdf": [
            {"action": "review document", "file": "~/Documents", "duration": 15},
            {"action": "check reference", "file": "~/Downloads", "duration": 10},
        ],
        "email": [
            {"action": "check inbox", "duration": 12},
            {"action": "read message", "duration": 8},
        ],
        "calculator": [
            {"action": "quick calculation", "duration": 5},
        ],
        "notes": [
            {"action": "jot down note", "duration": 8},
        ],
        "finder": [
            {"action": "browse files", "path": "~/Documents", "duration": 10},
            {"action": "search for file", "path": "~/Downloads", "duration": 12},
        ],
    }
    
    def __init__(self, os_ctrl: 'OSController', frequency: float = 0.2, 
                 smart: bool = False, vlm: 'VLMVerifier' = None):
        self.os = os_ctrl
        self.frequency = frequency  # Probability of distraction after each action
        self.smart = smart  # Use LLM for context-aware distractions
        self.vlm = vlm
        self.distractions_performed = []
        self.workflow_context = ""
        self.generated_distractions = []
        self.distraction_index = 0
    
    async def setup(self, workflow_name: str, workflow_desc: str = ""):
        """Setup context and generate smart distractions if enabled."""
        self.workflow_context = workflow_desc or workflow_name
        if self.smart and self.vlm:
            print("   💭 Generating context-aware distractions...")
            self.generated_distractions = await self.vlm.generate_distractions(
                self.workflow_context, count=10
            )
            if self.generated_distractions:
                print(f"   💭 Generated {len(self.generated_distractions)} smart distractions")
    
    def should_distract(self) -> bool:
        """Randomly decide if we should perform a distraction."""
        import random
        return random.random() < self.frequency
    
    def get_next_distraction(self) -> dict:
        """Get next distraction (smart or random template)."""
        import random
        
        if self.smart and self.generated_distractions:
            # Use LLM-generated distractions
            if self.distraction_index < len(self.generated_distractions):
                d = self.generated_distractions[self.distraction_index]
                self.distraction_index += 1
                return d
        
        # Fall back to random template
        dist_type = random.choice(list(self.TEMPLATES.keys()))
        template = random.choice(self.TEMPLATES[dist_type])
        return {"type": dist_type, **template}
    
    async def perform_distraction(self, distraction: dict = None) -> bool:
        """Execute a distraction action."""
        if distraction is None:
            distraction = self.get_next_distraction()
        
        dist_type = distraction.get("type", "browser")
        action = distraction.get("action", "checking something")
        duration = distraction.get("duration", 10)
        
        print(f"\\n   💭 DISTRACTION: {action}")
        
        try:
            if dist_type == "browser":
                await self._open_browser(distraction)
            elif dist_type == "pdf":
                await self._open_pdf(distraction)
            elif dist_type == "email":
                await self._check_email(distraction)
            elif dist_type == "calculator":
                await self._use_calculator(distraction)
            elif dist_type == "notes":
                await self._open_notes(distraction)
            elif dist_type == "finder":
                await self._browse_finder(distraction)
            
            # Record
            self.distractions_performed.append({
                "type": dist_type,
                "action": action,
                "timestamp": datetime.now().isoformat()
            })
            
            return True
        except Exception as e:
            print(f"   ⚠️  Distraction failed: {e}")
            return False
    
    async def _open_browser(self, d: dict):
        url = d.get("url", "https://google.com")
        duration = d.get("duration", 10)
        import subprocess
        
        if IS_WIN:
            os.startfile(url)
        elif IS_MAC:
            subprocess.Popen(["open", url])
        else:
            subprocess.Popen(["xdg-open", url])
        
        await asyncio.sleep(2)
        
        # Simulate reading
        for _ in range(int(duration / 3)):
            pyautogui.scroll(-2)
            await asyncio.sleep(1)
        
        # Close tab
        pyautogui.hotkey(MOD_KEY, "w")
        await asyncio.sleep(0.5)
    
    async def _open_pdf(self, d: dict):
        duration = d.get("duration", 10)
        import subprocess
        import glob
        
        pdfs = glob.glob(os.path.expanduser("~/Downloads/*.pdf")) + \\
               glob.glob(os.path.expanduser("~/Documents/*.pdf"))
        if pdfs:
            import random
            pdf = random.choice(pdfs)
            
            if IS_WIN:
                os.startfile(pdf)
            elif IS_MAC:
                subprocess.Popen(["open", pdf])
            else:
                subprocess.Popen(["xdg-open", pdf])
            
            await asyncio.sleep(2)
            
            # Scroll through
            for _ in range(int(duration / 2)):
                pyautogui.scroll(-3)
                await asyncio.sleep(0.5)
            
            # Close
            pyautogui.hotkey(MOD_KEY, "w")
        else:
            print("   (No PDFs found, skipping)")
    
    async def _check_email(self, d: dict):
        duration = d.get("duration", 10)
        import subprocess
        
        if IS_WIN:
            # Open default mail client
            try:
                os.startfile("mailto:")
            except Exception:
                subprocess.Popen(["start", "mailto:"], shell=True)
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Mail"])
        else:
            subprocess.Popen(["xdg-open", "mailto:"])
        
        await asyncio.sleep(3)
        await asyncio.sleep(duration - 3)
        
        # Hide/minimize
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "h")
    
    async def _use_calculator(self, d: dict):
        duration = d.get("duration", 5)
        import subprocess
        import random
        
        if IS_WIN:
            subprocess.Popen(["calc.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Calculator"])
        else:
            subprocess.Popen(["gnome-calculator"], stderr=subprocess.DEVNULL)
        
        await asyncio.sleep(1)
        
        # Type some numbers
        nums = [str(random.randint(1, 999)) for _ in range(3)]
        ops = ["+", "-", "*"]
        for i, num in enumerate(nums):
            pyautogui.typewrite(num)
            if i < len(nums) - 1:
                pyautogui.press(random.choice(ops))
        pyautogui.press("enter")
        
        await asyncio.sleep(duration)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "w")
    
    async def _open_notes(self, d: dict):
        duration = d.get("duration", 8)
        import subprocess
        
        if IS_WIN:
            subprocess.Popen(["notepad.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Notes"])
        else:
            subprocess.Popen(["gedit"], stderr=subprocess.DEVNULL)
        
        await asyncio.sleep(2)
        
        # Type a quick note
        if IS_MAC:
            pyautogui.hotkey("command", "n")
            await asyncio.sleep(0.5)
        note = f"TODO: {d.get('action', 'follow up')}"
        pyautogui.typewrite(note, interval=0.05)
        
        await asyncio.sleep(duration - 3)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
            await asyncio.sleep(0.3)
            pyautogui.press("tab")  # Move to "Don't Save"
            pyautogui.press("enter")
        else:
            pyautogui.hotkey(MOD_KEY, "h")  # Hide
    
    async def _browse_finder(self, d: dict):
        browse_path = d.get("path", "~/Documents")
        duration = d.get("duration", 10)
        import subprocess
        
        expanded = os.path.expanduser(browse_path)
        if IS_WIN:
            subprocess.Popen(["explorer", expanded])
        elif IS_MAC:
            subprocess.Popen(["open", expanded])
        else:
            subprocess.Popen(["xdg-open", expanded])
        
        await asyncio.sleep(2)
        
        # Browse around
        for _ in range(int(duration / 2)):
            pyautogui.press("down")
            await asyncio.sleep(0.3)
        
        await asyncio.sleep(1)
        if IS_WIN:
            pyautogui.hotkey("alt", "F4")
        else:
            pyautogui.hotkey(MOD_KEY, "w")
    
    def print_summary(self):
        if self.distractions_performed:
            print(f"\\n💭 Distractions performed: {len(self.distractions_performed)}")
            for d in self.distractions_performed:
                print(f"   - {d['type']}: {d['action']}")
    
    def save_log(self, output_dir: str = "./logs") -> str:
        """Save distraction log to JSON file."""
        if not self.distractions_performed:
            return None
        
        os.makedirs(output_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = os.path.join(output_dir, f"distractions_{timestamp}.json")
        
        log_data = {
            "session_timestamp": timestamp,
            "workflow_context": self.workflow_context,
            "mode": "smart" if self.smart else "random",
            "frequency": self.frequency,
            "total_distractions": len(self.distractions_performed),
            "distractions": self.distractions_performed
        }
        
        with open(log_path, "w") as f:
            json.dump(log_data, f, indent=2)
        
        print(f"   📄 Distraction log saved: {log_path}")
        return log_path


def _normalize_element_bbox(elem: dict, window_offset: tuple, title_bar_height: int,
                            screen_width: int, screen_height: int) -> dict:
    """Convert viewport-relative element bounds to screen-relative 0-1000 coords.

    Matches the coordinate system used by innervision-ml where VLM bounding boxes
    and click coordinates are all normalized to 0-1000 relative to the full screen.
    """
    screen_x = window_offset[0] + elem['x']
    screen_y = window_offset[1] + title_bar_height + elem['y']
    return {
        "bbox_x": int(screen_x / screen_width * 1000),
        "bbox_y": int(screen_y / screen_height * 1000),
        "bbox_width": int(elem['width'] / screen_width * 1000),
        "bbox_height": int(elem['height'] / screen_height * 1000),
    }


def _capture_screenshot(screenshots_dir: str, name: str) -> tuple[Optional[str], Optional["Image.Image"]]:
    """Capture a screenshot and save to *screenshots_dir*.

    Returns ``(saved_path, pil_image)``.  Both are ``None`` when Screen
    Recording permission is missing or the capture otherwise fails.
    """
    try:
        screenshot = pyautogui.screenshot()
        ts = datetime.now().strftime("%H%M%S")
        path = os.path.join(screenshots_dir, f"{ts}_{name}.png")
        screenshot.save(path)
        return path, screenshot
    except Exception as e:
        print(f"   ⚠️  Screenshot failed (grant Screen Recording permission): {e}")
        return None, None


# =============================================================================
# Verified Orchestrator
# =============================================================================
class VerifiedOrchestrator:
    def __init__(self, workflow: dict, app_url: str, speed: float = 1.0,
                 provider: str = "local", api_key: str = None, max_retries: int = 3,
                 screenshots_dir: str = None,
                 distractions: bool = False, distraction_freq: float = 0.2,
                 smart_distractions: bool = False):
        self.workflow = workflow
        self.app_url = app_url.rstrip('/')
        self.speed = speed
        self.max_retries = max_retries
        
        # Use temp directory if not specified (avoids read-only filesystem in packaged apps)
        if screenshots_dir is None:
            import tempfile
            screenshots_dir = os.path.join(tempfile.gettempdir(), 'synth-screenshots')
        self.screenshots_dir = screenshots_dir
        
        self.os = OSController(speed)
        self.verifier = VLMVerifier(provider, api_key)
        self.client = httpx.AsyncClient(timeout=10.0)
        self.window_offset = (0, 0)
        self.title_bar_height = 28  # Default, will be updated from app
        self.viewport_width = 1200   # Default, will be updated from app
        self.viewport_height = 800   # Default, will be updated from app
        self.screen_width, self.screen_height = pyautogui.size()
        
        # Distraction agent
        self.distractor = None
        if distractions:
            self.distractor = DistractionAgent(
                self.os, frequency=distraction_freq,
                smart=smart_distractions, vlm=self.verifier if smart_distractions else None
            )
        
        os.makedirs(screenshots_dir, exist_ok=True)
        self.stats = {"total": 0, "success": 0, "failed": 0, "retried": 0, "distractions": 0}
        self.session_log = []
        self.session_start = datetime.now().isoformat()
    
    async def connect(self, max_retries: int = 10, delay: float = 1.0):
        """Connect to the Electron app with retries."""
        for attempt in range(max_retries):
            try:
                resp = await self.client.get(f"{self.app_url}/status")
                data = resp.json()
                if not data.get('ready'):
                    raise Exception("App not ready")
                if data.get('window'):
                    self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
                print(f"   ✓ Connected on attempt {attempt + 1}")
                return
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"   Retry {attempt + 1}/{max_retries}: {e}")
                    await asyncio.sleep(delay)
                else:
                    raise Exception(f"All connection attempts failed: {e}")
    
    def _normalize_bbox(self, elem: dict) -> dict:
        return _normalize_element_bbox(
            elem, self.window_offset, self.title_bar_height,
            self.screen_width, self.screen_height,
        )

    def _visible_elements_list(self, elements: dict) -> list[dict]:
        return [
            {"id": eid, **self._normalize_bbox(elem)}
            for eid, elem in elements.items()
            if elem.get('visible', True)
        ]

    async def focus_window(self):
        await self.client.post(f"{self.app_url}/focus-window")
        await asyncio.sleep(0.3)
    
    async def get_elements(self) -> dict:
        resp = await self.client.get(f"{self.app_url}/elements")
        data = resp.json()
        # Update window offset, title bar height, and viewport size
        if data.get('window'):
            self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
            self.title_bar_height = data['window'].get('titleBarHeight', 28)
            self.viewport_width = data['window'].get('innerWidth', self.viewport_width)
            self.viewport_height = data['window'].get('innerHeight', self.viewport_height)
        return data
    
    async def navigate_to(self, screen_id: str):
        await self.client.post(f"{self.app_url}/navigate/{screen_id}")
        await asyncio.sleep(0.3)
    
    async def ensure_element_visible(self, element_id: str, elements: dict) -> dict:
        """Scroll with the mouse wheel until the target element is within the visible viewport.
        
        The safe zone excludes the fixed control panel at the bottom (~60px).
        Log panel starts hidden so we only reserve space for the control bar.
        Returns the refreshed elements dict after any scrolling.
        """
        PANEL_RESERVED = 60  # control panel (~52px) + small margin
        safe_bottom = self.viewport_height - PANEL_RESERVED
        max_scrolls = 10
        for scroll_num in range(max_scrolls):
            elem = elements.get(element_id)
            if not elem:
                return elements
            cy = elem['centerY']
            # Element is within the safe clickable area — no scroll needed
            if 0 <= cy <= safe_bottom:
                return elements
            # Move mouse to center of app, then scroll
            center_x = self.window_offset[0] + self.viewport_width // 2
            center_y = self.window_offset[1] + self.viewport_height // 2 + self.title_bar_height
            self.os.move_to(center_x, center_y, 0.15)
            direction = 'down' if cy > safe_bottom else 'up'
            scroll_amount = -3 if direction == 'down' else 3
            pyautogui.scroll(scroll_amount)
            print(f"   📜 Scroll {direction} to reach {element_id} (cy={cy}, safe={safe_bottom})")
            self.session_log.append({
                "timestamp": datetime.now().isoformat(),
                "event": "action",
                "action_type": "SCROLL",
                "direction": direction,
                "target": element_id,
                "element_cy": cy,
                "safe_bottom": safe_bottom,
                "scroll_iteration": scroll_num + 1,
                "elements": self._visible_elements_list(elements),
            })
            await asyncio.sleep(0.2)
            # Re-query bounds after scrolling
            state = await self.get_elements()
            elements = state.get('elements', {})
        return elements
    
    async def get_screen_text(self) -> dict:
        """Fetch current screen text from app (for OCR ground truth). Returns {} on failure."""
        try:
            resp = await self.client.get(f"{self.app_url}/screen-text")
            return resp.json()
        except Exception:
            return {}
    
    async def execute_recovery(self, recovery: str) -> bool:
        print(f"   🔧 Recovery: {recovery}")
        try:
            if recovery == Recovery.FOCUS_WINDOW:
                await self.focus_window()
            elif recovery in (Recovery.DISMISS_DIALOG, Recovery.PRESS_ESCAPE):
                self.os.press_key("escape")
            elif recovery == Recovery.PRESS_ENTER:
                self.os.press_key("enter")
            elif recovery == Recovery.SCROLL_DOWN:
                pyautogui.scroll(-3)
            elif recovery == Recovery.SCROLL_UP:
                pyautogui.scroll(3)
            elif recovery == Recovery.WAIT:
                await asyncio.sleep(2.0)
            await asyncio.sleep(0.3)
            return True
        except Exception as e:
            print(f"   ❌ Recovery failed: {e}")
            return False
    
    def capture(self, name: str) -> Optional[Image.Image]:
        """Capture screenshot. Returns None if screen capture fails (permissions)."""
        _, image = _capture_screenshot(self.screenshots_dir, name)
        return image
    
    async def _click_and_capture(self) -> tuple[str, dict]:
        """Click and capture (timestamp, ground_truth) mirroring production timing.

        Production screen-capture-desktop records clickUnixMs ~100ms after the
        physical click (post-AppleScript context lookup), then captures the JPEG
        frame later showing post-click screen state.
        """
        self.os.click()
        await asyncio.sleep(0.1)  # ~AppleScript round-trip
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        return ts, gt

    async def _type_and_capture(self, text: str) -> tuple[str, dict]:
        """Type text and capture (timestamp, ground_truth) after typing completes.

        Captures post-type screen state so GT matches what the frame recorder
        sees (keyboard frames are captured during/after keystrokes).
        """
        self.os.type_text(str(text))
        self.os.press_key('tab')
        await asyncio.sleep(0.15)
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        await asyncio.sleep(0.5 / self.speed)
        return ts, gt

    async def execute_verified(self, action: dict, elements: dict) -> tuple[bool, list[dict]]:
        action_type = (action.get('type') or '').lower()
        target = action.get('target_element_id') or action.get('element_id')
        self.stats["total"] += 1
        events: list[dict] = []

        for attempt in range(self.max_retries + 1):
            # Ensure target is scrolled into the visible viewport, then resolve coords
            x, y = None, None
            if target and target in elements:
                elements = await self.ensure_element_visible(target, elements)
                if target in elements:
                    elem = elements[target]
                    x = self.window_offset[0] + elem['centerX']
                    y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
            elif action.get('x') is not None and action.get('y') is not None:
                x = self.window_offset[0] + action['x']
                y = self.window_offset[1] + action['y'] + self.title_bar_height
            
            # Handle wait (auto-success, no coordinates needed)
            if action_type == 'wait':
                duration_ms = action.get('duration') or 1000
                await asyncio.sleep(duration_ms / 1000.0)
                print(f"   ⏳ Waiting {duration_ms}ms")
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "wait", "target": target or ""}]
                return (True, events)
            # Handle navigate (no coordinates needed)
            if action_type == 'navigate':
                target_sid = action.get('target_screen_id')
                if target_sid:
                    print(f"   🔀 Navigating to {target_sid}")
                    await self.navigate_to(target_sid)
                    await asyncio.sleep(0.3 / self.speed)
                    ts = datetime.now().isoformat()
                    gt = await self.get_screen_text()
                    self.stats["success"] += 1
                    events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "navigate", "target": target_sid}]
                    return (True, events)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                print(f"   ⚠️  Navigate with no target_screen_id")
                self.stats["failed"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "navigate", "target": ""}]
                return (False, events)
            
            # Handle type actions — emit click event + type event when focus click present
            if action_type in ('type', 'input', 'text_input'):
                text = action.get('value') or action.get('text', 'test')
                events = []
                if x is not None and y is not None:
                    self.os.move_to(x, y, 0.3)
                    await asyncio.sleep(0.1)
                    click_ts, click_gt = await self._click_and_capture()
                    print(f"   ⌨️  Typing at ({x},{y}): {text}")
                    events.append({"timestamp": click_ts, "ground_truth_text": click_gt, "action_type": "CLICK", "target": target or "input"})
                else:
                    # No coords: focus app, scroll input into view & click it
                    await self.focus_window()
                    await asyncio.sleep(0.15)
                    input_like = ('username', 'password', 'input', 'email', 'search', 'field', 'code', 'text')
                    for eid, elem in elements.items():
                        if any(k in eid.lower() for k in input_like):
                            elements = await self.ensure_element_visible(eid, elements)
                            if eid in elements:
                                elem = elements[eid]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                            self.os.move_to(x, y, 0.3)
                            await asyncio.sleep(0.1)
                            click_ts, click_gt = await self._click_and_capture()
                            print(f"   ⌨️  Typing into {eid!r}: {text}")
                            events.append({"timestamp": click_ts, "ground_truth_text": click_gt, "action_type": "CLICK", "target": eid})
                            break
                    else:
                        print(f"   ⌨️  Typing: {text}")
                type_ts, type_gt = await self._type_and_capture(text)
                events.append({"timestamp": type_ts, "ground_truth_text": type_gt, "action_type": action.get('type', 'type'), "target": target or "", "value": text})
                # Verify typing (skip if screenshot fails)
                screenshot = self.capture(target or 'type')
                if screenshot is None:
                    print(f"   ✅ Assumed success (no screenshot)")
                    self.stats["success"] += 1
                    return (True, events)
                success, confidence, _ = await self.verifier.verify(
                    screenshot, f"Typed '{text[:20]}...'", "Text should be entered"
                )
                if success:
                    print(f"   ✅ Verified ({confidence:.0%})")
                    self.stats["success"] += 1
                    return (True, events)
                self.stats["failed"] += 1
                return (False, events)
            
            # For non-type actions, coordinates are required
            if x is None or y is None:
                print(f"   ⚠️  No coordinates for action (element='{target}', x/y missing)")
                if attempt < self.max_retries:
                    await self.execute_recovery(Recovery.SCROLL_DOWN)
                    continue
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["failed"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": action_type, "target": target or ""}]
                return (False, events)

            # Execute action (click / button_click)
            if action_type in ('click', 'button_click'):
                print(f"   🖱️  Click at ({x}, {y})")
                self.os.move_to(x, y, 0.3)
                await asyncio.sleep(0.1)
                ts, gt = await self._click_and_capture()
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": action_type, "target": target or ""}]

            elif action_type == 'hover':
                print(f"   👆 Hover at ({x}, {y})")
                self.os.move_to(x, y, 0.3)
                await asyncio.sleep(0.5 / self.speed)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "HOVER", "target": target or ""}]
                return (True, events)

            elif action_type == 'drag':
                value = action.get('value') or '75'
                print(f"   ↔️  Drag at ({x}, {y}) to value {value}")
                self.os.move_to(x, y, 0.3)
                await asyncio.sleep(0.1)
                drag_offset = int(float(value)) - 50
                self.os.mouse_down()
                self.os.move_to(x + drag_offset, y, 0.3)
                self.os.mouse_up()
                await asyncio.sleep(0.2)
                ts = datetime.now().isoformat()
                gt = await self.get_screen_text()
                self.stats["success"] += 1
                events = [{"timestamp": ts, "ground_truth_text": gt, "action_type": "DRAG", "target": target or "", "value": value}]
                return (True, events)

            await asyncio.sleep(0.3 / self.speed)
            
            # Verify (skip if screenshot fails)
            screenshot = self.capture(target or 'action')
            if screenshot is None:
                print(f"   ✅ Assumed success (no screenshot)")
                self.stats["success"] += 1
                return (True, events)

            success, confidence, recovery = await self.verifier.verify(
                screenshot,
                f"Performed {action_type} on {target}",
                f"Action on {target} should succeed"
            )
            
            if success:
                print(f"   ✅ Verified ({confidence:.0%})")
                self.stats["success"] += 1
                return (True, events)
            else:
                print(f"   ⚠️  Verification failed")
                if recovery and recovery != Recovery.SKIP:
                    await self.execute_recovery(recovery)
                    self.stats["retried"] += 1
                elif recovery == Recovery.SKIP:
                    print(f"   ⏭️  Skipping")
                    self.stats["failed"] += 1
                    return (False, events)

                if attempt < self.max_retries:
                    print(f"   🔄 Retry {attempt + 1}/{self.max_retries}")
        
        self.stats["failed"] += 1
        return (False, events)
    
    async def play(self):
        screens = self.workflow.get('screens', [])
        actions = self.workflow.get('actions', [])
        iterations = self.workflow.get('iterations', 1)
        
        # Setup distractions if enabled
        if self.distractor:
            await self.distractor.setup(
                self.workflow.get('name', 'Workflow'),
                self.workflow.get('description', '')
            )
        
        total_screens = len(screens) * iterations
        screen_num = 0
        
        for iteration in range(iterations):
            if iterations > 1:
                print(f"\\n🔄 Iteration {iteration + 1}/{iterations}")
            
            for i, screen in enumerate(screens):
                screen_num += 1
                screen_id = _screen_id(screen)
                screen_name = _screen_name(screen)
                print(f"\\n📺 Screen {screen_num}/{total_screens}: {screen_name}")
                
                state = await self.get_elements()
                if state.get('screen') != screen_id:
                    await self.navigate_to(screen_id)
                    await asyncio.sleep(0.2)
                    state = await self.get_elements()
                
                ground_truth_text = await self.get_screen_text()
                elements = state.get('elements', {})
                screen_screenshot, _ = _capture_screenshot(self.screenshots_dir, screen_id)
                self.session_log.append({
                    "timestamp": datetime.now().isoformat(),
                    "event": "screen",
                    "screen_id": screen_id,
                    "screen_name": screen_name,
                    "iteration": iteration + 1,
                    "screen_index": i + 1,
                    "ground_truth_text": ground_truth_text,
                    "screenshot": os.path.basename(screen_screenshot) if screen_screenshot else None,
                    "elements": self._visible_elements_list(elements),
                })
                
                screen_actions = [a for a in actions if (a.get('screen_id') or a.get('screen')) == screen_id]
                
                for action in screen_actions:
                    # Check for pause (cross-platform)
                    await check_pause()
                    
                    success, action_events = await self.execute_verified(action, elements)
                    for evt in action_events:
                        entry = {
                            "timestamp": evt["timestamp"],
                            "event": "action",
                            "screen_id": screen_id,
                            "screen_name": screen_name,
                            "action_type": evt["action_type"],
                            "target": evt["target"],
                            "success": success,
                            "iteration": iteration + 1,
                            "screen_index": i + 1,
                            "ground_truth_text": evt["ground_truth_text"],
                        }
                        if "value" in evt:
                            entry["value"] = evt["value"]
                        if evt.get("target") and evt["target"] in elements:
                            entry.update(self._normalize_bbox(elements[evt["target"]]))
                        entry["elements"] = self._visible_elements_list(elements)
                        self.session_log.append(entry)
                    
                    # Maybe do a distraction after action
                    if self.distractor and self.distractor.should_distract():
                        await self.distractor.perform_distraction()
                        self.stats["distractions"] += 1
                        # Re-focus main app
                        await self.focus_window()
                
                if not screen_actions:
                    for elem_id, elem in elements.items():
                        if 'btn' in elem_id or 'button' in elem_id:
                            success, action_events = await self.execute_verified({'type': 'click', 'element_id': elem_id}, elements)
                            for evt in action_events:
                                entry = {
                                    "timestamp": evt["timestamp"],
                                    "event": "action",
                                    "screen_id": screen_id,
                                    "screen_name": screen_name,
                                    "action_type": evt["action_type"],
                                    "target": evt["target"],
                                    "success": success,
                                    "iteration": iteration + 1,
                                    "screen_index": i + 1,
                                    "ground_truth_text": evt["ground_truth_text"],
                                }
                                if "value" in evt:
                                    entry["value"] = evt["value"]
                                if evt.get("target") and evt["target"] in elements:
                                    entry.update(self._normalize_bbox(elements[evt["target"]]))
                                entry["elements"] = self._visible_elements_list(elements)
                                self.session_log.append(entry)
                            break
                
                # Maybe distract between screens
                if self.distractor and screen_num < total_screens and self.distractor.should_distract():
                    await self.distractor.perform_distraction()
                    self.stats["distractions"] += 1
                    await self.focus_window()
    
    def save_session_log(self) -> Optional[str]:
        """Write session log (screens and actions by timestamp) to JSON. Returns path or None."""
        if not self.session_log:
            return None
        try:
            ended_at = datetime.now().isoformat()
            log_path = os.path.join(
                self.screenshots_dir,
                f"session_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            )
            with open(log_path, "w") as f:
                json.dump({
                    "workflow_name": self.workflow.get("name", "Workflow"),
                    "started_at": self.session_start,
                    "ended_at": ended_at,
                    "screenshots_dir": self.screenshots_dir,
                    "display": {
                        "screen_width": self.screen_width,
                        "screen_height": self.screen_height,
                        "viewport_width": self.viewport_width,
                        "viewport_height": self.viewport_height,
                    },
                    "stats": self.stats,
                    "events": self.session_log,
                }, f, indent=2)
            return log_path
        except Exception as e:
            print(f"   ⚠️  Could not save session log: {e}")
            return None
    
    def print_summary(self):
        print("\\n" + "=" * 50)
        print("📊 SESSION SUMMARY")
        print("=" * 50)
        print(f"   Total actions: {self.stats['total']}")
        print(f"   ✅ Successful: {self.stats['success']}")
        print(f"   ❌ Failed: {self.stats['failed']}")
        print(f"   🔄 Retried: {self.stats['retried']}")
        if self.stats.get('distractions', 0) > 0:
            print(f"   💭 Distractions: {self.stats['distractions']}")
        if self.stats['total'] > 0:
            rate = self.stats['success'] / self.stats['total'] * 100
            print(f"   📈 Success rate: {rate:.1f}%")
        print(f"   📁 Screenshots: {self.screenshots_dir}")
        log_path = self.save_session_log()
        if log_path:
            print(f"   📄 Session log: {log_path}")
        print("=" * 50)
        
        if self.distractor:
            self.distractor.print_summary()
            self.distractor.save_log(self.screenshots_dir)
    
    def cleanup_screenshots(self, keep_failures: bool = True):
        """Remove screenshots after session. Optionally keep failure screenshots."""
        import glob
        files = glob.glob(os.path.join(self.screenshots_dir, "*.png"))
        removed = 0
        for f in files:
            if keep_failures and "_fail" in f:
                continue
            try:
                os.remove(f)
                removed += 1
            except:
                pass
        if removed:
            print(f"   🧹 Cleaned up {removed} screenshots")


# =============================================================================
# Simple Player (no verification)
# =============================================================================
class SimplePlayer:
    def __init__(self, workflow: dict, app_url: str, speed: float = 1.0,
                 distractions: bool = False, distraction_freq: float = 0.2,
                 smart_distractions: bool = False, api_key: str = None,
                 screenshots_dir: str = None):
        self.workflow = workflow
        self.app_url = app_url.rstrip('/')
        self.speed = speed
        self.os = OSController(speed)
        self.client = httpx.AsyncClient(timeout=10.0)
        self.window_offset = (0, 0)
        self.title_bar_height = 28  # Default, will be updated from app
        self.viewport_width = 1200   # Default, will be updated from app
        self.viewport_height = 800   # Default, will be updated from app
        self.screen_width, self.screen_height = pyautogui.size()
        self.session_log = []
        self.session_start = datetime.now().isoformat()
        import tempfile
        if screenshots_dir is None:
            screenshots_dir = os.path.join(tempfile.gettempdir(), 'synth-screenshots')
        self.screenshots_dir = screenshots_dir
        os.makedirs(self.screenshots_dir, exist_ok=True)
        self.log_dir = os.path.join(tempfile.gettempdir(), 'synth-session-logs')
        
        # Distraction agent
        self.distractor = None
        if distractions:
            vlm = VLMVerifier("gemini", api_key) if smart_distractions and api_key else None
            self.distractor = DistractionAgent(
                self.os, frequency=distraction_freq,
                smart=smart_distractions, vlm=vlm
            )
    
    async def connect(self, max_retries: int = 10, delay: float = 1.0):
        """Connect to the Electron app with retries."""
        for attempt in range(max_retries):
            try:
                resp = await self.client.get(f"{self.app_url}/status")
                data = resp.json()
                if data.get('window'):
                    self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
                    self.title_bar_height = data['window'].get('titleBarHeight', 28)
                print(f"   ✓ Connected on attempt {attempt + 1}")
                return
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"   Retry {attempt + 1}/{max_retries}: {e}")
                    await asyncio.sleep(delay)
                else:
                    raise Exception(f"All connection attempts failed: {e}")
    
    def _normalize_bbox(self, elem: dict) -> dict:
        return _normalize_element_bbox(
            elem, self.window_offset, self.title_bar_height,
            self.screen_width, self.screen_height,
        )

    def _visible_elements_list(self, elements: dict) -> list[dict]:
        return [
            {"id": eid, **self._normalize_bbox(elem)}
            for eid, elem in elements.items()
            if elem.get('visible', True)
        ]

    async def focus_window(self):
        await self.client.post(f"{self.app_url}/focus-window")
        await asyncio.sleep(0.3)
    
    async def get_elements(self) -> dict:
        resp = await self.client.get(f"{self.app_url}/elements")
        data = resp.json()
        # Update window offset, title bar height, and viewport size
        if data.get('window'):
            self.window_offset = (data['window'].get('x', 0), data['window'].get('y', 0))
            self.title_bar_height = data['window'].get('titleBarHeight', 28)
            self.viewport_width = data['window'].get('innerWidth', self.viewport_width)
            self.viewport_height = data['window'].get('innerHeight', self.viewport_height)
        return data
    
    async def navigate_to(self, screen_id: str):
        await self.client.post(f"{self.app_url}/navigate/{screen_id}")
        await asyncio.sleep(0.3)
    
    async def ensure_element_visible(self, element_id: str, elements: dict) -> dict:
        """Scroll with the mouse wheel until the target element is within the visible viewport.
        
        The safe zone excludes the fixed control panel at the bottom (~60px).
        Log panel starts hidden so we only reserve space for the control bar.
        Returns the refreshed elements dict after any scrolling.
        """
        PANEL_RESERVED = 60  # control panel (~52px) + small margin
        safe_bottom = self.viewport_height - PANEL_RESERVED
        max_scrolls = 10
        for scroll_num in range(max_scrolls):
            elem = elements.get(element_id)
            if not elem:
                return elements
            cy = elem['centerY']
            # Element is within the safe clickable area — no scroll needed
            if 0 <= cy <= safe_bottom:
                return elements
            # Move mouse to center of app, then scroll
            center_x = self.window_offset[0] + self.viewport_width // 2
            center_y = self.window_offset[1] + self.viewport_height // 2 + self.title_bar_height
            self.os.move_to(center_x, center_y, 0.15)
            direction = 'down' if cy > safe_bottom else 'up'
            scroll_amount = -3 if direction == 'down' else 3
            pyautogui.scroll(scroll_amount)
            print(f"   📜 Scroll {direction} to reach {element_id} (cy={cy}, safe={safe_bottom})")
            self.session_log.append({
                "timestamp": datetime.now().isoformat(),
                "event": "action",
                "action_type": "SCROLL",
                "direction": direction,
                "target": element_id,
                "element_cy": cy,
                "safe_bottom": safe_bottom,
                "scroll_iteration": scroll_num + 1,
                "elements": self._visible_elements_list(elements),
            })
            await asyncio.sleep(0.2)
            # Re-query bounds after scrolling
            state = await self.get_elements()
            elements = state.get('elements', {})
        return elements
    
    async def get_screen_text(self) -> dict:
        """Fetch current screen text from app (for OCR ground truth). Returns {} on failure."""
        try:
            resp = await self.client.get(f"{self.app_url}/screen-text")
            return resp.json()
        except Exception:
            return {}
    
    async def _click_and_capture(self) -> tuple[str, dict]:
        """Click and capture (timestamp, ground_truth) mirroring production timing.

        Production screen-capture-desktop records clickUnixMs ~100ms after the
        physical click (post-AppleScript context lookup), then captures the JPEG
        frame later showing post-click screen state.
        """
        self.os.click()
        await asyncio.sleep(0.1)  # ~AppleScript round-trip
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        return ts, gt

    async def _type_and_capture(self, text: str) -> tuple[str, dict]:
        """Type text and capture (timestamp, ground_truth) after typing completes.

        Captures post-type screen state so GT matches what the frame recorder
        sees (keyboard frames are captured during/after keystrokes).
        """
        self.os.type_text(str(text))
        self.os.press_key('tab')
        await asyncio.sleep(0.15)
        ts = datetime.now().isoformat()
        gt = await self.get_screen_text()
        await asyncio.sleep(0.5 / self.speed)
        return ts, gt

    def _save_session_log(self) -> Optional[str]:
        """Write session log to JSON. Returns path or None."""
        if not self.session_log:
            return None
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            ended_at = datetime.now().isoformat()
            log_path = os.path.join(
                self.log_dir,
                f"session_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            )
            with open(log_path, "w") as f:
                json.dump({
                    "workflow_name": self.workflow.get("name", "Workflow"),
                    "started_at": self.session_start,
                    "ended_at": ended_at,
                    "screenshots_dir": self.screenshots_dir,
                    "display": {
                        "screen_width": self.screen_width,
                        "screen_height": self.screen_height,
                        "viewport_width": self.viewport_width,
                        "viewport_height": self.viewport_height,
                    },
                    "events": self.session_log,
                }, f, indent=2)
            return log_path
        except Exception as e:
            print(f"   ⚠️  Could not save session log: {e}")
            return None
    
    async def play(self):
        screens = self.workflow.get('screens', [])
        actions = self.workflow.get('actions', [])
        iterations = self.workflow.get('iterations', 1)
        
        # Setup distractions if enabled
        if self.distractor:
            await self.distractor.setup(
                self.workflow.get('name', 'Workflow'),
                self.workflow.get('description', '')
            )
        
        total_screens = len(screens) * iterations
        screen_num = 0
        
        for iteration in range(iterations):
            if iterations > 1:
                print(f"\\n🔄 Iteration {iteration + 1}/{iterations}")
            
            for i, screen in enumerate(screens):
                screen_num += 1
                screen_id = _screen_id(screen)
                screen_name = _screen_name(screen)
                print(f"\\n📺 Screen {screen_num}/{total_screens}: {screen_name}")
                
                state = await self.get_elements()
                if state.get('screen') != screen_id:
                    await self.navigate_to(screen_id)
                    state = await self.get_elements()
                
                ground_truth_text = await self.get_screen_text()
                elements = state.get('elements', {})
                screen_screenshot, _ = _capture_screenshot(self.screenshots_dir, screen_id)
                self.session_log.append({
                    "timestamp": datetime.now().isoformat(),
                    "event": "screen",
                    "screen_id": screen_id,
                    "screen_name": screen_name,
                    "iteration": iteration + 1,
                    "screen_index": i + 1,
                    "ground_truth_text": ground_truth_text,
                    "screenshot": os.path.basename(screen_screenshot) if screen_screenshot else None,
                    "elements": self._visible_elements_list(elements),
                })
                
                screen_actions = [a for a in actions if (a.get('screen_id') or a.get('screen')) == screen_id]
                
                for action in screen_actions:
                    # Check for pause (cross-platform)
                    await check_pause()
                    
                    action_type = (action.get('type') or '').lower()
                    target = action.get('target_element_id') or action.get('element_id')
                    x, y = None, None
                    action_success = True
                    
                    # Ensure target is scrolled into the visible viewport, then resolve coords
                    if target and target in elements:
                        elements = await self.ensure_element_visible(target, elements)
                        if target in elements:
                            elem = elements[target]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                    # Fall back to x,y coordinates from action itself
                    elif action.get('x') is not None and action.get('y') is not None:
                        x = self.window_offset[0] + action['x']
                        y = self.window_offset[1] + action['y'] + self.title_bar_height
                    
                    ground_truth_text: dict = {}
                    action_timestamp: str = ""
                    action_events: list[dict] | None = None  # set by type branch only
                    # Handle wait (auto-success)
                    if action_type == 'wait':
                        duration_ms = action.get('duration') or 1000
                        await asyncio.sleep(duration_ms / 1000.0)
                        print(f"   ⏳ Waiting {duration_ms}ms")
                        action_timestamp = datetime.now().isoformat()
                        ground_truth_text = await self.get_screen_text()
                    # Handle navigate
                    elif action_type == 'navigate':
                        target_sid = action.get('target_screen_id')
                        if target_sid:
                            print(f"   🔀 Navigating to {target_sid}")
                            await self.navigate_to(target_sid)
                            await asyncio.sleep(0.3 / self.speed)
                            state = await self.get_elements()
                            elements = state.get('elements', {})
                            action_timestamp = datetime.now().isoformat()
                            ground_truth_text = await self.get_screen_text()
                        else:
                            print(f"   ⚠️  Navigate with no target_screen_id")
                            action_success = False
                    # Handle type actions — emit click event + type event when focus click present
                    elif action_type in ('type', 'input', 'text_input'):
                        text = action.get('value') or action.get('text', 'test')
                        action_events = []
                        if x is not None and y is not None:
                            self.os.move_to(x, y, 0.3)
                            click_ts, click_gt = await self._click_and_capture()
                            print(f"   ⌨️  Typing at ({x},{y}): {text}")
                            action_events.append({"timestamp": click_ts, "ground_truth_text": click_gt, "action_type": "CLICK", "target": target or "input"})
                        else:
                            # No coords: focus app, scroll input into view & click it
                            await self.focus_window()
                            await asyncio.sleep(0.15)
                            input_like = ('username', 'password', 'input', 'email', 'search', 'field', 'code', 'text')
                            for eid, elem in elements.items():
                                if any(k in eid.lower() for k in input_like):
                                    elements = await self.ensure_element_visible(eid, elements)
                                    if eid in elements:
                                        elem = elements[eid]
                                    x = self.window_offset[0] + elem['centerX']
                                    y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                                    self.os.move_to(x, y, 0.3)
                                    click_ts, click_gt = await self._click_and_capture()
                                    print(f"   ⌨️  Typing into {eid!r}: {text}")
                                    action_events.append({"timestamp": click_ts, "ground_truth_text": click_gt, "action_type": "CLICK", "target": eid})
                                    break
                            else:
                                print(f"   ⌨️  Typing: {text}")
                        type_ts, type_gt = await self._type_and_capture(text)
                        action_events.append({"timestamp": type_ts, "ground_truth_text": type_gt, "action_type": action.get('type', 'type'), "target": target or "", "value": text})
                        
                        if self.distractor and self.distractor.should_distract():
                            await self.distractor.perform_distraction()
                            await self.focus_window()
                    
                    elif action_type == 'hover' and x is not None and y is not None:
                        print(f"   👆 Hover at ({x},{y})")
                        self.os.move_to(x, y, 0.3)
                        await asyncio.sleep(0.5 / self.speed)
                        action_timestamp = datetime.now().isoformat()
                        ground_truth_text = await self.get_screen_text()

                    elif action_type == 'drag' and x is not None and y is not None:
                        value = action.get('value') or '75'
                        print(f"   ↔️  Drag at ({x},{y}) to value {value}")
                        self.os.move_to(x, y, 0.3)
                        await asyncio.sleep(0.1)
                        drag_offset = int(float(value)) - 50
                        self.os.mouse_down()
                        self.os.move_to(x + drag_offset, y, 0.3)
                        self.os.mouse_up()
                        await asyncio.sleep(0.2)
                        action_timestamp = datetime.now().isoformat()
                        ground_truth_text = await self.get_screen_text()

                    elif x is not None and y is not None:
                        if action_type in ('click', 'button_click'):
                            print(f"   🖱️  Click at ({x},{y})")
                            self.os.move_to(x, y, 0.3)
                            action_timestamp, ground_truth_text = await self._click_and_capture()
                        
                        await asyncio.sleep(0.3 / self.speed)
                        
                        # Maybe distract after action
                        if self.distractor and self.distractor.should_distract():
                            await self.distractor.perform_distraction()
                            await self.focus_window()
                    else:
                        print(f"   ⚠️  Skipping action (no coordinates): {action_type}")
                        action_success = False
                    # Append to session log — type branch uses action_events list, others single entry
                    if action_events is not None:
                        for evt in action_events:
                            entry = {
                                "timestamp": evt["timestamp"],
                                "event": "action",
                                "screen_id": screen_id,
                                "screen_name": screen_name,
                                "action_type": evt["action_type"],
                                "target": evt["target"],
                                "success": action_success,
                                "iteration": iteration + 1,
                                "screen_index": i + 1,
                                "ground_truth_text": evt["ground_truth_text"],
                            }
                            if "value" in evt:
                                entry["value"] = evt["value"]
                            if evt.get("target") and evt["target"] in elements:
                                entry.update(self._normalize_bbox(elements[evt["target"]]))
                            entry["elements"] = self._visible_elements_list(elements)
                            self.session_log.append(entry)
                    else:
                        action_entry = {
                            "timestamp": action_timestamp,
                            "event": "action",
                            "screen_id": screen_id,
                            "screen_name": screen_name,
                            "action_type": action.get('type', ''),
                            "target": target,
                            "success": action_success,
                            "iteration": iteration + 1,
                            "screen_index": i + 1,
                            "ground_truth_text": ground_truth_text,
                        }
                        if target and target in elements:
                            action_entry.update(self._normalize_bbox(elements[target]))
                        action_entry["elements"] = self._visible_elements_list(elements)
                        self.session_log.append(action_entry)
                
                if not screen_actions:
                    for elem_id, elem in elements.items():
                        if 'btn' in elem_id or 'button' in elem_id:
                            # Scroll element into view with mouse wheel
                            elements = await self.ensure_element_visible(elem_id, elements)
                            if elem_id in elements:
                                elem = elements[elem_id]
                            x = self.window_offset[0] + elem['centerX']
                            y = self.window_offset[1] + elem['centerY'] + self.title_bar_height
                            self.os.move_to(x, y, 0.3)
                            click_ts, ground_truth_text = await self._click_and_capture()
                            fallback_entry = {
                                "timestamp": click_ts,
                                "event": "action",
                                "screen_id": screen_id,
                                "screen_name": screen_name,
                                "action_type": "CLICK",
                                "target": elem_id,
                                "success": True,
                                "iteration": iteration + 1,
                                "screen_index": i + 1,
                                "ground_truth_text": ground_truth_text,
                            }
                            if elem_id in elements:
                                fallback_entry.update(self._normalize_bbox(elements[elem_id]))
                            fallback_entry["elements"] = self._visible_elements_list(elements)
                            self.session_log.append(fallback_entry)
                            break
                
                # Maybe distract between screens
                if self.distractor and screen_num < total_screens and self.distractor.should_distract():
                    await self.distractor.perform_distraction()
                    await self.focus_window()
        
        log_path = self._save_session_log()
        if log_path:
            print(f"\\n📄 Session log: {log_path}")
        if self.distractor:
            self.distractor.print_summary()
            self.distractor.save_log(self.log_dir)


# =============================================================================
# Main
# =============================================================================
async def run(args):
    print(f"🎮 Synth Endpoint Orchestrator")
    print(f"   Workflow: {args.workflow}")
    print(f"   Speed: {args.speed}x")
    print(f"   Mode: {'VERIFIED' if args.verify else 'SIMPLE'}")
    if args.verify:
        print(f"   Provider: {args.provider}")
    if args.distractions:
        mode = "SMART" if args.smart_distractions else "RANDOM"
        print(f"   💭 Distractions: {mode} ({int(args.distraction_freq * 100)}% chance)")
    if args.loop:
        print(f"   🔄 Loop: ENABLED (continuous)")
    
    with open(args.workflow) as f:
        workflow = json.load(f)
    
    print(f"\\n📋 {workflow.get('name', 'Workflow')}")
    print(f"   Screens: {len(workflow.get('screens', []))}")
    
    loop_count = 0
    while True:
        loop_count += 1
        
        if args.loop and loop_count > 1:
            print(f"\\n{'='*50}")
            print(f"🔄 LOOP #{loop_count}")
            print(f"{'='*50}")
        
        if args.verify:
            player = VerifiedOrchestrator(
                workflow, args.app_url, args.speed,
                args.provider, args.api_key, args.retries, args.screenshots,
                args.distractions, args.distraction_freq, args.smart_distractions
            )
        else:
            player = SimplePlayer(
                workflow, args.app_url, args.speed,
                args.distractions, args.distraction_freq, args.smart_distractions, args.api_key,
                args.screenshots
            )
        
        print("\\n🔌 Connecting...")
        try:
            await player.connect()
        except Exception as e:
            print(f"❌ Cannot connect: {e}")
            if args.loop:
                print("   Retrying in 5 seconds...")
                await asyncio.sleep(5)
                continue
            return False
        
        await player.focus_window()
        
        if loop_count == 1:
            print("\\n⏱️  Starting in 3...")
            for i in range(3, 0, -1):
                print(f"   {i}...")
                time.sleep(1)
        
        print("\\n▶️  Playing...")
        await player.play()
        
        if args.verify:
            player.print_summary()
            if args.cleanup:
                player.cleanup_screenshots(keep_failures=True)
        
        if not args.loop:
            break
        
        print("\\n✅ Loop complete! Restarting...")
        await asyncio.sleep(2)  # Brief pause between loops
    
    print("\\n✅ Complete!")
    return True


def main():
    parser = argparse.ArgumentParser(description='Synth Orchestrator with VLM Verification & Distractions')
    parser.add_argument('--workflow', '-w', required=True, help='Workflow JSON file')
    parser.add_argument('--app-url', '-u', default='http://localhost:9876')
    parser.add_argument('--speed', '-s', type=float, default=1.0)
    parser.add_argument('--verify', '-v', action='store_true', help='Enable VLM verification')
    parser.add_argument('--provider', '-p', choices=['local', 'gemini'], default='local')
    parser.add_argument('--api-key', '-k', help='Gemini API key')
    parser.add_argument('--retries', '-r', type=int, default=3, help='Max retries per action')
    parser.add_argument('--screenshots', default=None, help='Screenshots directory (default: system temp)')
    parser.add_argument('--cleanup', '-c', action='store_true', help='Clean up screenshots after session (keeps failures)')
    parser.add_argument('--loop', '-l', action='store_true', help='Loop continuously (restart when finished)')
    # Distraction options
    parser.add_argument('--distractions', '-d', action='store_true', help='Enable random distractions')
    parser.add_argument('--distraction-freq', '-f', type=float, default=0.2, help='Distraction frequency 0.0-1.0')
    parser.add_argument('--smart-distractions', action='store_true', help='Use LLM for context-aware distractions')
    # Cross-platform pause support
    parser.add_argument('--pause-flag', default=None, help='Path to pause flag file (for Windows pause/resume)')
    args = parser.parse_args()
    
    # Setup cross-platform pause if flag path provided
    if args.pause_flag:
        set_pause_flag_path(args.pause_flag)
    
    success = asyncio.run(run(args))
    sys.exit(0 if success else 1)


if __name__ == '__main__':
    main()
'''
        (orch_dir / "orchestrator_bundle.py").write_text(orchestrator_code, encoding='utf-8')
        
        # Write requirements
        (orch_dir / "requirements.txt").write_text("pyautogui>=0.9.54\npynput>=1.7.6\nhttpx>=0.25.0\n", encoding='utf-8')
        
        # Write README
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

## macOS Permissions
Grant Terminal accessibility permissions:
System Settings → Privacy & Security → Accessibility → Terminal ✓
"""
        (orch_dir / "README.md").write_text(readme, encoding='utf-8')