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
const autoRunOptions = {{
  speed: parseFloat(getArgValue('--speed') || '1.0'),
  verify: (getArgValue('--playback-mode') || 'verified') !== 'deterministic',
  provider: getArgValue('--provider') || 'gemini',
  distractions: hasArg('--distractions'),
  distractionFreq: parseFloat(getArgValue('--distraction-freq') || '0.2'),
  cleanup: !hasArg('--no-cleanup'),
  loop: hasArg('--loop'),
  verifySampleRate: parseFloat(getArgValue('--verify-sample-rate') || '1.0'),
  geminiModel: getArgValue('--gemini-model') || 'gemini-3.5-flash-lite',
}};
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
    width: 1200, height: 800, x: 100, y: 100,
    webPreferences: {{ nodeIntegration: true, contextIsolation: false }},
    title: '{self.workflow.get("name", "App")}'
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
    if (req.method === 'GET' && url.pathname === '/scroll-position') {{
      const id = ++responseId;
      const timeout = setTimeout(() => {{ pendingResponses.delete(id); res.end(JSON.stringify({{ error: 'timeout' }})); }}, 2000);
      pendingResponses.set(id, {{ resolve: (d) => res.end(JSON.stringify(d)), timeout }});
      mainWindow.webContents.send('get-scroll-position', id);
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
ipcMain.on('scroll-position-response', (event, id, data) => {{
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
  const verifySampleRate = Number.isFinite(options.verifySampleRate) ? options.verifySampleRate : 1.0;
  const geminiModel = options.geminiModel || 'gemini-3.5-flash-lite';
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
    const pythonCmd = isWin ? 'python' : 'python3';
    cmd = pythonCmd;
    args = [pythonScript, '--workflow', tempWorkflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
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
    }});
    
    orchestratorProcess.on('close', (code) => {{
      console.log('[Orchestrator] exited with code', code);
      orchestratorProcess = null;
      safeSend('orchestrator-stopped', code);
      // Clean up temp file
      try {{ fs.unlinkSync(tempWorkflowPath); }} catch (e) {{}}
      if (autoRun && code === 0) {{
        app.quit();
      }}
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
      <header tabindex="-1"><h1>${{screen.title}}</h1><span class="screen-id">${{screenId}}</span></header>
      <main tabindex="-1"><form class="form" onsubmit="return false;">${{screen.elements.map(renderElement).join('')}}</form></main>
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
  return {{ screen: currentScreenId, window: {{ x: window.screenX, y: window.screenY, titleBarHeight, innerWidth: window.innerWidth, innerHeight: window.innerHeight, controlPanelTop: cpTop }}, elements }};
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
ipcRenderer.on('get-scroll-position', (e, id) => {{
  const app = document.getElementById('app');
  const screen = app ? app.querySelector('.screen') : null;
  const activeEl = document.activeElement;
  ipcRenderer.send('scroll-position-response', id, {{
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
    activeElement: activeEl ? `${{activeEl.tagName}}#${{activeEl.id || activeEl.dataset?.elementId || ''}}` : null,
    scrollable: document.body.scrollHeight > document.documentElement.clientHeight,
  }});
}});

let _lastWheelTs = 0;
document.addEventListener('wheel', (evt) => {{
  const now = Date.now();
  if (now - _lastWheelTs > 300) {{
    console.log(`[wheel] deltaY=${{evt.deltaY}} scrollY=${{window.scrollY}} scrollable=${{document.body.scrollHeight > document.documentElement.clientHeight}} active=${{document.activeElement?.tagName}}#${{document.activeElement?.id || ''}}`);
    _lastWheelTs = now;
  }}
}}, {{ passive: true }});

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

ipcRenderer.on('auto-start-playback', async (event, options = {{}}) => {{
  const verifyCb = document.getElementById('verify-cb');
  if (verifyCb) verifyCb.checked = options.verify !== false;
  if (playBtn) playBtn.disabled = true;
  if (pauseBtn) {{ pauseBtn.disabled = false; pauseBtn.textContent = '⏸ Pause'; }}
  if (stopBtn) stopBtn.disabled = false;
  isPaused = false;
  if (statusEl) {{
    statusEl.textContent = options.verify === false ? 'Running deterministic...' : 'Running + Verify...';
    statusEl.className = 'running';
  }}
  const result = await ipcRenderer.invoke('start-orchestrator', options);
  if (!result.success) {{
    if (statusEl) {{ statusEl.textContent = 'Error: ' + result.error; statusEl.className = 'error'; }}
    if (playBtn) playBtn.disabled = false;
    if (pauseBtn) pauseBtn.disabled = true;
    if (stopBtn) stopBtn.disabled = true;
  }}
}});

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
