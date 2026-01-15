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
from typing import Optional


def generate_electron_app(
    workflow_path: Path,
    output_dir: Path,
    install_deps: bool = True
) -> Path:
    """
    Generate an Electron app from a workflow definition.
    
    Args:
        workflow_path: Path to workflow JSON file
        output_dir: Directory to generate app in
        install_deps: Whether to run npm install
        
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
        print("📦 Installing dependencies...")
        subprocess.run(
            ["npm", "install"],
            cwd=output_dir,
            capture_output=True
        )
    
    print(f"✅ App generated: {output_dir}")
    return output_dir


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
                "appId": f"com.innervision.synth.{name}",
                "productName": self.workflow.get("name", "Synth App"),
                "mac": {"category": "public.app-category.business"},
                "win": {"target": ["nsis", "portable"]}
            }
        }
        
        (self.output_dir / "package.json").write_text(json.dumps(pkg, indent=2))
        
    def _write_main_js(self) -> None:
        start_screen = self.workflow.get("start_screen_id") or \
                       (self.workflow["screens"][0]["id"] if self.workflow.get("screens") else "screen_1")
        
        code = f'''const {{ app, BrowserWindow, ipcMain }} = require('electron');
const {{ spawn }} = require('child_process');
const path = require('path');
const http = require('http');
const fs = require('fs');

let mainWindow;
let controlServer;
let orchestratorProcess = null;
let currentScreen = '{start_screen}';
const pendingResponses = new Map();
let responseId = 0;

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
ipcMain.on('screen-changed', (event, screenId) => {{ currentScreen = screenId; }});

// Orchestrator launch handler
ipcMain.handle('start-orchestrator', async (event, options = {{}}) => {{
  if (orchestratorProcess) {{
    return {{ success: false, error: 'Orchestrator already running' }};
  }}
  
  const speed = options.speed || 1.0;
  const workflowPath = path.join(__dirname, '../renderer/workflow.json');
  
  // Try bundled executable first, then fall back to Python
  const orchestratorDir = path.join(__dirname, '../../orchestrator');
  const bundledExe = process.platform === 'win32' 
    ? path.join(orchestratorDir, 'orchestrator.exe')
    : path.join(orchestratorDir, 'orchestrator');
  
  let cmd, args;
  if (fs.existsSync(bundledExe)) {{
    cmd = bundledExe;
    args = ['--workflow', workflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
  }} else {{
    // Fall back to Python script
    const pythonScript = path.join(orchestratorDir, 'orchestrator_bundle.py');
    cmd = 'python3';
    args = [pythonScript, '--workflow', workflowPath, '--app-url', 'http://localhost:9876', '--speed', String(speed)];
  }}
  
  try {{
    orchestratorProcess = spawn(cmd, args, {{ stdio: 'pipe' }});
    
    orchestratorProcess.stdout.on('data', (data) => {{
      mainWindow.webContents.send('orchestrator-output', data.toString());
    }});
    
    orchestratorProcess.stderr.on('data', (data) => {{
      mainWindow.webContents.send('orchestrator-output', data.toString());
    }});
    
    orchestratorProcess.on('close', (code) => {{
      orchestratorProcess = null;
      mainWindow.webContents.send('orchestrator-stopped', code);
    }});
    
    return {{ success: true }};
  }} catch (err) {{
    return {{ success: false, error: err.message }};
  }}
}});

ipcMain.handle('stop-orchestrator', async () => {{
  if (orchestratorProcess) {{
    orchestratorProcess.kill();
    orchestratorProcess = null;
    return {{ success: true }};
  }}
  return {{ success: false, error: 'Not running' }};
}});

app.whenReady().then(createWindow);
app.on('window-all-closed', () => {{ 
  if (orchestratorProcess) orchestratorProcess.kill();
  if (controlServer) controlServer.close(); 
  if (process.platform !== 'darwin') app.quit(); 
}});
'''
        (self.output_dir / "src" / "main" / "index.js").write_text(code)
        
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
    <button id="stop-btn" title="Stop playback" disabled>■ Stop</button>
    <button id="reset-btn" title="Reset to first screen">↺ Reset</button>
    <span id="status">Ready</span>
  </div>
  <script src="renderer.js"></script>
</body>
</html>'''
        (self.output_dir / "src" / "renderer" / "index.html").write_text(html)
        
    def _write_renderer_js(self) -> None:
        screens_config = self._build_screens_config()
        navigation = self._build_navigation()
        start_screen = self.workflow.get("start_screen_id") or \
                       (self.workflow["screens"][0]["id"] if self.workflow.get("screens") else "screen_1")
        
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
  
  ipcRenderer.send('screen-changed', screenId);
  const first = document.querySelector('input, select, button');
  if (first) first.focus();
}}

function renderElement(el) {{
  const attrs = `id="${{el.id}}" data-element-id="${{el.id}}" tabindex="${{el.tabIndex || 0}}"`;
  switch (el.type) {{
    case 'text': case 'password': case 'email':
      return `<div class="form-group"><label>${{el.label}}</label><input type="${{el.type}}" ${{attrs}} placeholder="${{el.placeholder || el.label}}"/></div>`;
    case 'select':
      return `<div class="form-group"><label>${{el.label}}</label><select ${{attrs}}><option value="">Select...</option>${{(el.options||[]).map(o => `<option value="${{o}}">${{o}}</option>`).join('')}}</select></div>`;
    case 'button':
      return `<div class="form-group button-group"><button type="button" ${{attrs}} class="btn">${{el.label}}</button></div>`;
    default:
      return `<div class="form-group"><label>${{el.label}}</label><span ${{attrs}}>${{el.value || ''}}</span></div>`;
  }}
}}

function getAllElementBounds() {{
  const elements = {{}};
  document.querySelectorAll('[data-element-id]').forEach(el => {{
    const r = el.getBoundingClientRect();
    elements[el.dataset.elementId] = {{
      id: el.dataset.elementId,
      x: Math.round(r.x), y: Math.round(r.y),
      width: Math.round(r.width), height: Math.round(r.height),
      centerX: Math.round(r.x + r.width/2), centerY: Math.round(r.y + r.height/2)
    }};
  }});
  return {{ screen: currentScreenId, window: {{ x: window.screenX, y: window.screenY }}, elements }};
}}

ipcRenderer.on('get-elements', (e, id) => ipcRenderer.send('elements-response', id, getAllElementBounds()));
ipcRenderer.on('navigate', (e, screenId) => renderScreen(screenId));
ipcRenderer.on('highlight-element', (e, elemId) => {{
  const el = document.querySelector(`[data-element-id="${{elemId}}"]`);
  if (el) {{ el.classList.add('highlighted'); setTimeout(() => el.classList.remove('highlighted'), 500); }}
}});

// Control panel
const playBtn = document.getElementById('play-btn');
const stopBtn = document.getElementById('stop-btn');
const resetBtn = document.getElementById('reset-btn');
const statusEl = document.getElementById('status');

playBtn?.addEventListener('click', async () => {{
  playBtn.disabled = true;
  stopBtn.disabled = false;
  statusEl.textContent = 'Running...';
  statusEl.className = 'running';
  const result = await ipcRenderer.invoke('start-orchestrator', {{ speed: 0.8 }});
  if (!result.success) {{
    statusEl.textContent = 'Error: ' + result.error;
    statusEl.className = 'error';
    playBtn.disabled = false;
    stopBtn.disabled = true;
  }}
}});

stopBtn?.addEventListener('click', async () => {{
  await ipcRenderer.invoke('stop-orchestrator');
  statusEl.textContent = 'Stopped';
  statusEl.className = '';
  playBtn.disabled = false;
  stopBtn.disabled = true;
}});

resetBtn?.addEventListener('click', () => renderScreen('{start_screen}'));

ipcRenderer.on('orchestrator-output', (e, text) => console.log('[Orchestrator]', text));
ipcRenderer.on('orchestrator-stopped', (e, code) => {{
  statusEl.textContent = code === 0 ? 'Complete!' : 'Stopped (code ' + code + ')';
  statusEl.className = code === 0 ? 'complete' : '';
  playBtn.disabled = false;
  stopBtn.disabled = true;
}});

document.addEventListener('DOMContentLoaded', () => renderScreen(currentScreenId));
'''
        (self.output_dir / "src" / "renderer" / "renderer.js").write_text(code)
        
    def _build_screens_config(self) -> dict:
        config = {}
        for screen in self.workflow.get("screens", []):
            elements = screen.get("elements") or self._default_elements(screen)
            config[screen["id"]] = {
                "title": screen.get("name", screen["id"]),
                "elements": [
                    {
                        "id": e.get("id", f"elem_{i}"),
                        "type": self._map_type(e.get("type", "text")),
                        "label": e.get("label") or e.get("text") or f"Field {i+1}",
                        "placeholder": e.get("placeholder"),
                        "options": e.get("options"),
                        "tabIndex": i + 1
                    }
                    for i, e in enumerate(elements)
                ]
            }
        return config
    
    def _default_elements(self, screen: dict) -> list:
        name = (screen.get("name") or "").lower()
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
            for e in elements:
                if e.get("type") == "button":
                    nav[e.get("id", f"btn_{i}")] = screens[i + 1]["id"]
        return nav
        
    def _write_styles_css(self) -> None:
        style = self.workflow.get("style", "").lower()
        css = self._get_style_css(style)
        css += self._get_control_panel_css()
        (self.output_dir / "src" / "renderer" / "styles.css").write_text(css)
    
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
#stop-btn { background: #ef4444; color: white; }
#stop-btn:hover:not(:disabled) { background: #dc2626; }
#reset-btn { background: #3b82f6; color: white; }
#reset-btn:hover { background: #2563eb; }
button:disabled { opacity: 0.5; cursor: not-allowed; }
#status { margin-left: auto; font-size: 13px; color: #888; }
#status.running { color: #22c55e; }
#status.complete { color: #22c55e; font-weight: bold; }
#status.error { color: #ef4444; }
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
main { flex: 1; padding: 8px; background: var(--bg); }
.form { background: var(--bg2); border: 2px groove #fff; padding: 12px; max-width: 500px; }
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
main { flex: 1; padding: 8px; background: var(--bg); }
.form { background: var(--bg2); border: 2px groove #dfdfdf; padding: 8px; max-width: 400px; }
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
main { flex: 1; }
.form { max-width: 600px; }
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
            json.dumps(self.workflow, indent=2)
        )
