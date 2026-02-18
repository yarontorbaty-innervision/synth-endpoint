/**
 * Auto-generates Electron apps from workflow definitions.
 * 
 * Takes a workflow JSON and creates a complete Electron app with:
 * - Screens for each workflow screen
 * - UI elements (forms, buttons, inputs)
 * - Navigation between screens
 * - Control server for playback coordination
 */

import * as fs from 'fs';
import * as path from 'path';

interface UIElement {
  id: string;
  type: string;
  label?: string;
  text?: string;
  placeholder?: string;
  options?: string[];
  position?: string;
}

interface Screen {
  id: string;
  name: string;
  description?: string;
  elements?: UIElement[];
  timestamp?: number;
  source_frame?: string;
}

interface Action {
  id: string;
  type: string;
  screen_id?: string;
  element_id?: string;
  value?: string;
  next_screen_id?: string;
}

interface Workflow {
  id: string;
  name: string;
  description?: string;
  screens: Screen[];
  actions: Action[];
  start_screen_id?: string;
}

export class ElectronAppGenerator {
  private workflow: Workflow;
  private outputDir: string;

  constructor(workflow: Workflow, outputDir: string) {
    this.workflow = workflow;
    this.outputDir = outputDir;
  }

  /**
   * Generate the complete Electron app
   */
  generate(): void {
    console.log(`Generating Electron app: ${this.workflow.name}`);
    
    // Create directory structure
    this.createDirectories();
    
    // Generate files
    this.generatePackageJson();
    this.generateMainJs();
    this.generatePreloadJs();
    this.generateIndexHtml();
    this.generateRendererJs();
    this.generateStylesCss();
    this.generateWorkflowJson();
    this.copyOrchestratorFiles();
    
    console.log(`✅ App generated in: ${this.outputDir}`);
  }

  private createDirectories(): void {
    const dirs = [
      this.outputDir,
      path.join(this.outputDir, 'src'),
      path.join(this.outputDir, 'src', 'main'),
      path.join(this.outputDir, 'src', 'renderer'),
      path.join(this.outputDir, 'orchestrator'),
    ];
    
    for (const dir of dirs) {
      if (!fs.existsSync(dir)) {
        fs.mkdirSync(dir, { recursive: true });
      }
    }
  }

  private generatePackageJson(): void {
    const appName = this.workflow.name.toLowerCase().replace(/[^a-z0-9]+/g, '-');
    
    const pkg = {
      name: appName,
      version: '1.0.0',
      description: this.workflow.description || `Generated from workflow: ${this.workflow.name}`,
      main: 'src/main/index.js',
      author: 'Innervision',
      scripts: {
        start: 'electron .',
        build: 'electron-builder',
        'build:mac': 'electron-builder --mac',
        'build:win': 'electron-builder --win'
      },
      devDependencies: {
        electron: '^28.0.0',
        'electron-builder': '^24.9.1'
      },
      build: {
        appId: `com.innervision.synth.${appName}`,
        productName: this.workflow.name,
        mac: { category: 'public.app-category.business' },
        win: { target: ['nsis', 'portable'] }
      }
    };
    
    fs.writeFileSync(
      path.join(this.outputDir, 'package.json'),
      JSON.stringify(pkg, null, 2)
    );
  }

  private generateMainJs(): void {
    const code = `const { app, BrowserWindow, ipcMain } = require('electron');
const path = require('path');
const http = require('http');
const { spawn } = require('child_process');

let mainWindow;
let controlServer;
let orchestratorProcess = null;
let currentScreen = '${this.workflow.start_screen_id || this.workflow.screens[0]?.id || 'screen_1'}';

const pendingResponses = new Map();
let responseId = 0;

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 800,
    x: 100,
    y: 100,
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
    },
    title: '${this.workflow.name}'
  });

  mainWindow.loadFile(path.join(__dirname, '../renderer/index.html'));
  startControlServer();
}

// Start Python orchestrator for real mouse/keyboard playback
ipcMain.on('start-playback', (event, options) => {
  if (orchestratorProcess) {
    mainWindow.webContents.send('playback-status', { status: 'error', message: 'Playback already running' });
    return;
  }
  
  const workflowPath = path.join(__dirname, '../renderer/workflow.json');
  const pythonPath = options.pythonPath || 'python3';
  const orchestratorPath = path.join(__dirname, '../../orchestrator/orchestrator_bundle.py');
  
  console.log('Starting orchestrator:', pythonPath, orchestratorPath);
  mainWindow.webContents.send('playback-status', { status: 'starting' });
  
  orchestratorProcess = spawn(pythonPath, [
    orchestratorPath,
    '--workflow', workflowPath,
    '--app-url', 'http://localhost:3456',
    '--speed', String(options.speed || 1.0),
    '--delay', '2'
  ], {
    env: { ...process.env, PYTHONUNBUFFERED: '1' }
  });
  
  orchestratorProcess.stdout.on('data', (data) => {
    const text = data.toString();
    console.log('[Orchestrator]', text);
    mainWindow.webContents.send('playback-output', { type: 'stdout', data: text });
  });
  
  orchestratorProcess.stderr.on('data', (data) => {
    const text = data.toString();
    console.error('[Orchestrator]', text);
    mainWindow.webContents.send('playback-output', { type: 'stderr', data: text });
  });
  
  orchestratorProcess.on('close', (code) => {
    console.log('Orchestrator exited with code:', code);
    mainWindow.webContents.send('playback-status', { 
      status: code === 0 ? 'complete' : 'error',
      code 
    });
    orchestratorProcess = null;
  });
  
  orchestratorProcess.on('error', (err) => {
    console.error('Orchestrator error:', err);
    mainWindow.webContents.send('playback-status', { status: 'error', message: err.message });
    orchestratorProcess = null;
  });
});

ipcMain.on('stop-playback', () => {
  if (orchestratorProcess) {
    orchestratorProcess.kill();
    orchestratorProcess = null;
    mainWindow.webContents.send('playback-status', { status: 'stopped' });
  }
});

function startControlServer() {
  controlServer = http.createServer(async (req, res) => {
    res.setHeader('Content-Type', 'application/json');
    res.setHeader('Access-Control-Allow-Origin', '*');
    
    const url = new URL(req.url, 'http://localhost');
    
    if (req.method === 'GET' && url.pathname === '/status') {
      res.end(JSON.stringify({
        screen: currentScreen,
        window: mainWindow ? mainWindow.getBounds() : null,
        ready: true
      }));
      return;
    }
    
    if (req.method === 'GET' && url.pathname === '/elements') {
      const id = ++responseId;
      const timeout = setTimeout(() => {
        pendingResponses.delete(id);
        res.end(JSON.stringify({ error: 'timeout', elements: {} }));
      }, 3000);
      pendingResponses.set(id, { resolve: (data) => res.end(JSON.stringify(data)), timeout });
      mainWindow.webContents.send('get-elements', id);
      return;
    }
    
    if (req.method === 'POST' && url.pathname.startsWith('/navigate/')) {
      const screenId = url.pathname.replace('/navigate/', '');
      currentScreen = screenId;
      mainWindow.webContents.send('navigate', screenId);
      res.end(JSON.stringify({ success: true, screen: screenId }));
      return;
    }
    
    if (req.method === 'POST' && url.pathname === '/focus-window') {
      mainWindow.show();
      mainWindow.focus();
      res.end(JSON.stringify({ success: true }));
      return;
    }
    
    if (req.method === 'POST' && url.pathname === '/reset') {
      currentScreen = '${this.workflow.start_screen_id || this.workflow.screens[0]?.id || 'screen_1'}';
      mainWindow.webContents.send('navigate', currentScreen);
      res.end(JSON.stringify({ success: true, screen: currentScreen }));
      return;
    }
    
    if (req.method === 'POST' && url.pathname.startsWith('/highlight/')) {
      const elementId = url.pathname.replace('/highlight/', '');
      mainWindow.webContents.send('highlight-element', elementId);
      res.end(JSON.stringify({ success: true }));
      return;
    }
    
    if (req.method === 'GET' && url.pathname === '/focused-element') {
      const id = ++responseId;
      const timeout = setTimeout(() => {
        pendingResponses.delete(id);
        res.end(JSON.stringify({ focused: null }));
      }, 1000);
      pendingResponses.set(id, { resolve: (data) => res.end(JSON.stringify(data)), timeout });
      mainWindow.webContents.send('get-focused-element', id);
      return;
    }
    
    res.statusCode = 404;
    res.end(JSON.stringify({ error: 'Not found' }));
  });
  
  controlServer.listen(3456, () => {
    console.log('🎮 Control server on http://localhost:3456');
  });
}

ipcMain.on('elements-response', (event, id, elements) => {
  const pending = pendingResponses.get(id);
  if (pending) {
    clearTimeout(pending.timeout);
    pendingResponses.delete(id);
    pending.resolve(elements);
  }
});

ipcMain.on('focused-element-response', (event, id, data) => {
  const pending = pendingResponses.get(id);
  if (pending) {
    clearTimeout(pending.timeout);
    pendingResponses.delete(id);
    pending.resolve(data);
  }
});

ipcMain.on('screen-changed', (event, screenId) => {
  currentScreen = screenId;
});

app.whenReady().then(createWindow);

app.on('window-all-closed', () => {
  if (controlServer) controlServer.close();
  if (process.platform !== 'darwin') app.quit();
});
`;
    
    fs.writeFileSync(path.join(this.outputDir, 'src', 'main', 'index.js'), code);
  }

  private generatePreloadJs(): void {
    const code = `// Preload script - empty for now as we use nodeIntegration
`;
    fs.writeFileSync(path.join(this.outputDir, 'src', 'main', 'preload.js'), code);
  }

  private generateIndexHtml(): void {
    const html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'">
  <title>${this.workflow.name}</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <div id="playback-controls">
    <button id="play-btn" class="control-btn play" title="Play Session (real mouse/keyboard)">▶</button>
    <button id="stop-btn" class="control-btn stop" disabled title="Stop Playback">◼</button>
    <span id="playback-status">Ready</span>
  </div>
  <div id="app"></div>
  <div id="playback-log" class="hidden">
    <div class="log-header">
      <span>Playback Log</span>
      <button id="close-log">✕</button>
    </div>
    <div id="log-content"></div>
  </div>
  <script src="renderer.js"></script>
</body>
</html>
`;
    fs.writeFileSync(path.join(this.outputDir, 'src', 'renderer', 'index.html'), html);
  }

  private generateRendererJs(): void {
    const screens = this.workflow.screens;
    const screensJson = JSON.stringify(this.buildScreensConfig(), null, 2);
    const navigationJson = JSON.stringify(this.buildNavigationConfig(), null, 2);
    
    const code = `const { ipcRenderer } = require('electron');

// Screen definitions
const screens = ${screensJson};

// Navigation rules (button -> next screen)
const navigation = ${navigationJson};

let currentScreenId = '${this.workflow.start_screen_id || screens[0]?.id || 'screen_1'}';

function renderScreen(screenId) {
  const screen = screens[screenId];
  if (!screen) {
    console.error('Unknown screen:', screenId);
    return;
  }
  
  currentScreenId = screenId;
  
  const container = document.getElementById('app');
  container.innerHTML = \`
    <div class="screen" data-screen="\${screenId}">
      <header>
        <h1>\${screen.title}</h1>
        <span class="screen-id">\${screenId}</span>
      </header>
      <main>
        <form class="form" onsubmit="return false;">
          \${screen.elements.map(el => renderElement(el)).join('')}
        </form>
      </main>
    </div>
  \`;
  
  setupListeners();
  ipcRenderer.send('screen-changed', screenId);
  
  const firstInput = container.querySelector('input, select, button');
  if (firstInput) firstInput.focus();
}

function renderElement(el) {
  const tt = el.tooltip ? \` data-tooltip="\${el.tooltip}"\` : (el.type === 'button' ? \` data-tooltip="Click to \${el.label}"\` : '');
  const attrs = \`id="\${el.id}" data-element-id="\${el.id}" tabindex="\${el.tabIndex || 0}"\${tt}\`;
  
  switch (el.type) {
    case 'text':
    case 'password':
    case 'email':
    case 'date':
    case 'number':
      return \`
        <div class="form-group" data-element-container="\${el.id}">
          <label for="\${el.id}">\${el.label}</label>
          <input type="\${el.type}" \${attrs} placeholder="\${el.placeholder || el.label}" />
        </div>\`;
    
    case 'textarea':
      return \`
        <div class="form-group" data-element-container="\${el.id}">
          <label for="\${el.id}">\${el.label}</label>
          <textarea \${attrs} placeholder="\${el.placeholder || el.label}" rows="3"></textarea>
        </div>\`;
    
    case 'select':
      return \`
        <div class="form-group" data-element-container="\${el.id}">
          <label for="\${el.id}">\${el.label}</label>
          <select \${attrs}>
            <option value="">Select...</option>
            \${(el.options || []).map(opt => \`<option value="\${opt}">\${opt}</option>\`).join('')}
          </select>
        </div>\`;
    
    case 'button':
      return \`
        <div class="form-group button-group" data-element-container="\${el.id}">
          <button type="button" \${attrs} class="btn \${el.variant || 'primary'}">\${el.label}</button>
        </div>\`;
    
    case 'label':
      return \`
        <div class="form-group readonly" data-element-container="\${el.id}">
          <label>\${el.label}</label>
          <span \${attrs} class="value">\${el.value || ''}</span>
        </div>\`;
    
    case 'slider':
    case 'range':
      return \`
        <div class="form-group" data-element-container="\${el.id}">
          <label for="\${el.id}">\${el.label}: <span id="\${el.id}_val">\${el.value || 50}</span></label>
          <input type="range" \${attrs} min="\${el.min || 0}" max="\${el.max || 100}" value="\${el.value || 50}" oninput="document.getElementById('\${el.id}_val').textContent=this.value" />
        </div>\`;
    
    default:
      return \`<div data-element-container="\${el.id}">\${el.label || el.id}</div>\`;
  }
}

function setupListeners() {
  document.querySelectorAll('[data-element-id]').forEach(el => {
    el.addEventListener('focus', () => el.classList.add('focused'));
    el.addEventListener('blur', () => el.classList.remove('focused'));
  });
  
  document.querySelectorAll('button').forEach(btn => {
    btn.addEventListener('click', () => handleButtonClick(btn.id));
  });
}

function handleButtonClick(buttonId) {
  const nextScreen = navigation[buttonId];
  if (nextScreen) {
    const btn = document.getElementById(buttonId);
    btn.classList.add('clicked');
    setTimeout(() => renderScreen(nextScreen), 200);
  }
}

function getElementBounds(elementId) {
  const el = document.querySelector(\`[data-element-id="\${elementId}"]\`);
  if (!el) return null;
  const rect = el.getBoundingClientRect();
  return {
    id: elementId,
    x: Math.round(rect.x),
    y: Math.round(rect.y),
    width: Math.round(rect.width),
    height: Math.round(rect.height),
    centerX: Math.round(rect.x + rect.width / 2),
    centerY: Math.round(rect.y + rect.height / 2)
  };
}

function getAllElementBounds() {
  const elements = {};
  document.querySelectorAll('[data-element-id]').forEach(el => {
    const bounds = getElementBounds(el.dataset.elementId);
    if (bounds) elements[el.dataset.elementId] = bounds;
  });
  return {
    screen: currentScreenId,
    window: { x: window.screenX, y: window.screenY },
    elements
  };
}

// IPC handlers
ipcRenderer.on('get-elements', (event, requestId) => {
  ipcRenderer.send('elements-response', requestId, getAllElementBounds());
});

ipcRenderer.on('navigate', (event, screenId) => {
  renderScreen(screenId);
});

ipcRenderer.on('highlight-element', (event, elementId) => {
  const el = document.querySelector(\`[data-element-id="\${elementId}"]\`);
  if (el) {
    el.classList.add('highlighted');
    setTimeout(() => el.classList.remove('highlighted'), 500);
  }
});

ipcRenderer.on('get-focused-element', (event, requestId) => {
  const focused = document.activeElement;
  ipcRenderer.send('focused-element-response', requestId, {
    focused: focused?.dataset?.elementId || null
  });
});

// Playback controls
const playBtn = document.getElementById('play-btn');
const stopBtn = document.getElementById('stop-btn');
const statusEl = document.getElementById('playback-status');
const logEl = document.getElementById('playback-log');
const logContent = document.getElementById('log-content');
const closeLog = document.getElementById('close-log');

playBtn.addEventListener('click', () => {
  playBtn.disabled = true;
  stopBtn.disabled = false;
  statusEl.textContent = 'Starting...';
  logEl.classList.remove('hidden');
  logContent.innerHTML = '';
  
  ipcRenderer.send('start-playback', { speed: 1.0 });
});

stopBtn.addEventListener('click', () => {
  ipcRenderer.send('stop-playback');
});

closeLog.addEventListener('click', () => {
  logEl.classList.add('hidden');
});

ipcRenderer.on('playback-status', (event, data) => {
  statusEl.textContent = data.status === 'complete' ? 'Complete ✓' : 
                         data.status === 'error' ? 'Error: ' + (data.message || 'Unknown') :
                         data.status === 'stopped' ? 'Stopped' :
                         data.status;
  
  if (data.status !== 'starting') {
    playBtn.disabled = false;
    stopBtn.disabled = true;
  }
});

ipcRenderer.on('playback-output', (event, data) => {
  const line = document.createElement('div');
  line.className = 'log-line ' + data.type;
  line.textContent = data.data;
  logContent.appendChild(line);
  logContent.scrollTop = logContent.scrollHeight;
});

// Initialize
document.addEventListener('DOMContentLoaded', () => {
  renderScreen(currentScreenId);
});
`;
    
    fs.writeFileSync(path.join(this.outputDir, 'src', 'renderer', 'renderer.js'), code);
  }

  private buildScreensConfig(): Record<string, any> {
    const config: Record<string, any> = {};
    
    for (const screen of this.workflow.screens) {
      config[screen.id] = {
        title: screen.name || screen.id,
        elements: this.generateElementsForScreen(screen)
      };
    }
    
    return config;
  }

  private generateElementsForScreen(screen: Screen): any[] {
    // If screen has elements, use them
    if (screen.elements && screen.elements.length > 0) {
      return screen.elements.map((el, i) => ({
        id: el.id || `elem_${i}`,
        type: this.mapElementType(el.type),
        label: el.label || el.text || el.placeholder || `Element ${i + 1}`,
        placeholder: el.placeholder,
        options: el.options,
        tabIndex: i + 1
      }));
    }
    
    // Otherwise generate default elements based on screen name/type
    return this.generateDefaultElements(screen);
  }

  private generateDefaultElements(screen: Screen): any[] {
    const name = (screen.name || '').toLowerCase();
    
    // Login screen
    if (name.includes('login') || name.includes('sign in')) {
      return [
        { id: 'username', type: 'text', label: 'Username', tabIndex: 1 },
        { id: 'password', type: 'password', label: 'Password', tabIndex: 2 },
        { id: 'login-btn', type: 'button', label: 'Sign In', tabIndex: 3 }
      ];
    }
    
    // Form screen
    if (name.includes('form') || name.includes('entry') || name.includes('record')) {
      return [
        { id: 'field1', type: 'text', label: 'Field 1', tabIndex: 1 },
        { id: 'field2', type: 'text', label: 'Field 2', tabIndex: 2 },
        { id: 'field3', type: 'select', label: 'Select Option', options: ['Option A', 'Option B', 'Option C'], tabIndex: 3 },
        { id: 'submit-btn', type: 'button', label: 'Submit', tabIndex: 4 }
      ];
    }
    
    // List screen
    if (name.includes('list') || name.includes('table') || name.includes('view')) {
      return [
        { id: 'search', type: 'text', label: 'Search', tabIndex: 1 },
        { id: 'filter', type: 'select', label: 'Filter', options: ['All', 'Active', 'Archived'], tabIndex: 2 },
        { id: 'new-btn', type: 'button', label: '+ New', tabIndex: 3 }
      ];
    }
    
    // Default
    return [
      { id: 'action-btn', type: 'button', label: 'Continue', tabIndex: 1 }
    ];
  }

  private mapElementType(type: string): string {
    const typeMap: Record<string, string> = {
      'text_input': 'text',
      'password_input': 'password',
      'dropdown': 'select',
      'button': 'button',
      'textarea': 'textarea',
      'label': 'label',
      'checkbox': 'checkbox'
    };
    return typeMap[type] || type || 'text';
  }

  private buildNavigationConfig(): Record<string, string> {
    const nav: Record<string, string> = {};
    
    // Build from actions
    for (const action of this.workflow.actions) {
      if (action.next_screen_id && action.element_id) {
        nav[action.element_id] = action.next_screen_id;
      }
    }
    
    // Also connect screens sequentially if no explicit navigation
    for (let i = 0; i < this.workflow.screens.length - 1; i++) {
      const current = this.workflow.screens[i];
      const next = this.workflow.screens[i + 1];
      
      // Find buttons on this screen and connect to next
      const elements = this.generateElementsForScreen(current);
      const buttons = elements.filter(e => e.type === 'button');
      
      for (const btn of buttons) {
        if (!nav[btn.id]) {
          nav[btn.id] = next.id;
        }
      }
    }
    
    return nav;
  }

  private generateStylesCss(): void {
    const css = `:root {
  --bg-primary: #1a1a2e;
  --bg-secondary: #16213e;
  --accent: #e94560;
  --accent-hover: #ff6b6b;
  --text-primary: #eaeaea;
  --text-secondary: #a0a0a0;
  --input-bg: #0d1b2a;
  --input-border: #1b3a5c;
}

* { margin: 0; padding: 0; box-sizing: border-box; }

body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  background: var(--bg-primary);
  color: var(--text-primary);
  min-height: 100vh;
}

.screen {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  animation: fadeIn 0.3s ease;
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}

header {
  background: var(--bg-secondary);
  padding: 20px 30px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid var(--input-border);
}

header h1 { font-size: 1.4rem; font-weight: 600; }
.screen-id { font-size: 0.75rem; color: var(--text-secondary); background: var(--bg-primary); padding: 4px 12px; border-radius: 12px; }

main {
  flex: 1;
  padding: 40px;
  display: flex;
  justify-content: center;
}

.form {
  width: 100%;
  max-width: 450px;
  background: var(--bg-secondary);
  padding: 30px;
  border-radius: 12px;
  border: 1px solid var(--input-border);
}

.form-group { margin-bottom: 20px; }
.form-group label {
  display: block;
  font-size: 0.875rem;
  color: var(--text-secondary);
  margin-bottom: 8px;
}

input, select, textarea {
  width: 100%;
  padding: 12px 16px;
  font-size: 1rem;
  color: var(--text-primary);
  background: var(--input-bg);
  border: 2px solid var(--input-border);
  border-radius: 8px;
  outline: none;
  transition: border-color 0.2s;
}

input:focus, select:focus, textarea:focus {
  border-color: var(--accent);
}

.button-group { margin-top: 25px; }

.btn {
  width: 100%;
  padding: 14px;
  font-size: 1rem;
  font-weight: 600;
  border: none;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
}

.btn.primary, .btn {
  background: var(--accent);
  color: white;
}

.btn:hover { background: var(--accent-hover); }
.btn:active, .btn.clicked { transform: scale(0.98); }

.focused::after {
  content: '';
  position: absolute;
  inset: -3px;
  border: 2px solid var(--accent);
  border-radius: 10px;
  pointer-events: none;
}

.highlighted { animation: highlight 0.5s ease; }

@keyframes highlight {
  50% { box-shadow: 0 0 20px var(--accent); }
}

.readonly .value {
  display: block;
  padding: 12px;
  background: var(--input-bg);
  border-radius: 8px;
  font-weight: 600;
  color: var(--accent);
}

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

/* Playback Controls */
#playback-controls {
  position: fixed;
  top: 10px;
  right: 10px;
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--bg-secondary);
  padding: 8px 12px;
  border-radius: 8px;
  border: 1px solid var(--input-border);
  z-index: 1000;
}

.control-btn {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 6px;
  font-size: 14px;
  cursor: pointer;
  transition: all 0.2s;
}

.control-btn.play {
  background: #00d4aa;
  color: #0a0a12;
}

.control-btn.stop {
  background: #ff4466;
  color: white;
}

.control-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.control-btn:not(:disabled):hover {
  transform: scale(1.1);
}

#playback-status {
  font-size: 12px;
  color: var(--text-secondary);
  min-width: 80px;
}

/* Playback Log */
#playback-log {
  position: fixed;
  bottom: 10px;
  right: 10px;
  width: 400px;
  max-height: 200px;
  background: var(--bg-secondary);
  border: 1px solid var(--input-border);
  border-radius: 8px;
  z-index: 1000;
  overflow: hidden;
}

#playback-log.hidden { display: none; }

.log-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 12px;
  background: var(--bg-primary);
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.log-header button {
  background: none;
  border: none;
  color: var(--text-secondary);
  cursor: pointer;
  font-size: 14px;
}

#log-content {
  padding: 8px;
  max-height: 150px;
  overflow-y: auto;
  font-family: monospace;
  font-size: 11px;
}

.log-line { 
  padding: 2px 0;
  white-space: pre-wrap;
  word-break: break-all;
}

.log-line.stdout { color: var(--text-secondary); }
.log-line.stderr { color: #ffaa00; }
`;
    fs.writeFileSync(path.join(this.outputDir, 'src', 'renderer', 'styles.css'), css);
  }

  private generateWorkflowJson(): void {
    fs.writeFileSync(
      path.join(this.outputDir, 'src', 'renderer', 'workflow.json'),
      JSON.stringify(this.workflow, null, 2)
    );
  }

  private copyOrchestratorFiles(): void {
    // Generate standalone orchestrator script
    const orchestratorCode = `#!/usr/bin/env python3
"""
Standalone Orchestrator for ${this.workflow.name}
Real mouse/keyboard control for workflow playback.

Usage:
    python orchestrator_bundle.py --workflow workflow.json --app-url http://localhost:3456
"""

import argparse
import asyncio
import json
import sys
import time
import httpx

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
except ImportError:
    print("ERROR: pyautogui not installed. Run: pip install pyautogui")
    sys.exit(1)


class OSController:
    """Controls mouse and keyboard at OS level."""
    
    def __init__(self, human_like=True, typing_wpm=60):
        self.human_like = human_like
        self.char_delay = 60.0 / (typing_wpm * 5)
    
    def move_to(self, x, y, duration=0.3):
        pyautogui.moveTo(x, y, duration=duration)
    
    def click(self, x=None, y=None, button='left'):
        if x is not None and y is not None:
            pyautogui.click(x, y, button=button)
        else:
            pyautogui.click(button=button)
    
    def type_text(self, text):
        for char in text:
            pyautogui.typewrite(char if char.isascii() else '', interval=0)
            if not char.isascii():
                pyautogui.press('space')
                pyautogui.press('backspace')
            time.sleep(self.char_delay * (0.8 + 0.4 * __import__('random').random()))
    
    def press_key(self, key):
        pyautogui.press(key)
    
    def hotkey(self, *keys):
        pyautogui.hotkey(*keys)


class CoordinatedPlayer:
    """Plays workflow with real mouse/keyboard, coordinated with Electron app."""
    
    TITLE_BAR_OFFSET = 28
    
    def __init__(self, workflow, app_url, speed=1.0):
        self.workflow = workflow
        self.app_url = app_url.rstrip('/')
        self.speed = speed
        self.controller = OSController()
        self.client = None
        self.window_offset = (0, 0)
    
    async def connect(self):
        self.client = httpx.AsyncClient(timeout=10.0)
        resp = await self.client.get(f"{self.app_url}/status")
        data = resp.json()
        if data.get('window'):
            self.window_offset = (data['window']['x'], data['window']['y'])
        return data.get('ready', False)
    
    async def focus_window(self):
        await self.client.post(f"{self.app_url}/focus-window")
        await asyncio.sleep(0.5)
    
    async def get_elements(self):
        resp = await self.client.get(f"{self.app_url}/elements")
        return resp.json()
    
    async def navigate_to(self, screen_id):
        await self.client.post(f"{self.app_url}/navigate/{screen_id}")
        await asyncio.sleep(0.3)
    
    def get_absolute_coords(self, element):
        x = self.window_offset[0] + element['centerX']
        y = self.window_offset[1] + element['centerY'] + self.TITLE_BAR_OFFSET
        return x, y
    
    async def click_element(self, element_id):
        data = await self.get_elements()
        element = data.get('elements', {}).get(element_id)
        if not element:
            print(f"  ⚠ Element not found: {element_id}")
            return False
        
        x, y = self.get_absolute_coords(element)
        print(f"  → Click {element_id} at ({x}, {y})")
        self.controller.move_to(x, y, duration=0.3 / self.speed)
        await asyncio.sleep(0.1 / self.speed)
        self.controller.click()
        await asyncio.sleep(0.2 / self.speed)
        return True
    
    async def type_in_element(self, element_id, text):
        await self.click_element(element_id)
        await asyncio.sleep(0.1 / self.speed)
        print(f"  → Type: {text[:30]}{'...' if len(text) > 30 else ''}")
        self.controller.type_text(text)
        await asyncio.sleep(0.2 / self.speed)
    
    async def play_workflow(self):
        screens = {s['id']: s for s in self.workflow.get('screens', [])}
        actions = self.workflow.get('actions', [])
        
        for i, action in enumerate(actions):
            action_type = action.get('type', 'click')
            element_id = action.get('element_id')
            value = action.get('value', '')
            next_screen = action.get('next_screen_id')
            
            print(f"[{i+1}/{len(actions)}] {action_type}", end='')
            if element_id:
                print(f" → {element_id}", end='')
            print()
            
            if action_type == 'click' and element_id:
                await self.click_element(element_id)
            elif action_type == 'type' and element_id:
                await self.type_in_element(element_id, value)
            elif action_type == 'type' and value:
                self.controller.type_text(value)
            elif action_type == 'navigate' and next_screen:
                await self.navigate_to(next_screen)
            elif action_type == 'wait':
                duration = action.get('duration', 1000) / 1000
                await asyncio.sleep(duration / self.speed)
            elif action_type == 'hotkey':
                keys = value.split('+')
                self.controller.hotkey(*keys)
            
            if next_screen:
                await self.navigate_to(next_screen)
            
            await asyncio.sleep(0.3 / self.speed)


async def main(workflow_path, app_url, speed, delay):
    if delay > 0:
        print(f"Starting in {delay} seconds...")
        await asyncio.sleep(delay)
    
    with open(workflow_path) as f:
        workflow = json.load(f)
    
    print(f"🎮 Orchestrator: {workflow.get('name', 'Unknown')}")
    print(f"   Screens: {len(workflow.get('screens', []))}")
    print(f"   Actions: {len(workflow.get('actions', []))}")
    print()
    
    player = CoordinatedPlayer(workflow, app_url, speed)
    
    print("🔌 Connecting to app...")
    try:
        await player.connect()
        print("   ✓ Connected")
    except Exception as e:
        print(f"   ✗ Failed: {e}")
        return
    
    print("🪟 Focusing window...")
    await player.focus_window()
    
    print()
    print("▶ Starting playback...")
    print("-" * 40)
    
    await player.play_workflow()
    
    print("-" * 40)
    print("✅ Playback complete!")


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--workflow', '-w', required=True)
    parser.add_argument('--app-url', '-u', default='http://localhost:3456')
    parser.add_argument('--speed', '-s', type=float, default=1.0)
    parser.add_argument('--delay', '-d', type=float, default=0)
    args = parser.parse_args()
    
    asyncio.run(main(args.workflow, args.app_url, args.speed, args.delay))
`;

    fs.writeFileSync(
      path.join(this.outputDir, 'orchestrator', 'orchestrator_bundle.py'),
      orchestratorCode
    );

    // Generate requirements.txt
    const requirements = `pyautogui>=0.9.54
httpx>=0.26.0
`;
    fs.writeFileSync(
      path.join(this.outputDir, 'orchestrator', 'requirements.txt'),
      requirements
    );

    // Generate README for orchestrator
    const readme = `# Orchestrator - Real Mouse/Keyboard Playback

This orchestrator uses real OS-level mouse and keyboard control to play back
the workflow, making it indistinguishable from actual user input.

## Setup

1. Install Python 3.8+
2. Install dependencies:
   \`\`\`
   pip install -r requirements.txt
   \`\`\`

3. On macOS, grant accessibility permissions to your terminal app:
   System Preferences > Security & Privacy > Privacy > Accessibility

## Usage

The orchestrator is automatically started when you click the Play button in the app.

To run manually:
\`\`\`
python orchestrator_bundle.py --workflow ../src/renderer/workflow.json
\`\`\`

Options:
- \`--app-url\`: URL of the Electron app (default: http://localhost:3456)
- \`--speed\`: Playback speed multiplier (default: 1.0)
- \`--delay\`: Seconds to wait before starting (default: 0)
`;

    fs.writeFileSync(
      path.join(this.outputDir, 'orchestrator', 'README.md'),
      readme
    );
  }
}

// CLI entry point
if (require.main === module) {
  const args = process.argv.slice(2);
  
  if (args.length < 2) {
    console.log('Usage: npx ts-node auto-generator.ts <workflow.json> <output-dir>');
    process.exit(1);
  }
  
  const [workflowPath, outputDir] = args;
  
  const workflow = JSON.parse(fs.readFileSync(workflowPath, 'utf-8'));
  const generator = new ElectronAppGenerator(workflow, outputDir);
  generator.generate();
}

// ElectronAppGenerator is already exported via the class declaration
