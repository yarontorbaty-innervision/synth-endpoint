const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const path = require('path');
const { spawn } = require('child_process');
const fs = require('fs');

let mainWindow;

function createWindow() {
    mainWindow = new BrowserWindow({
        width: 1400,
        height: 900,
        minWidth: 1000,
        minHeight: 700,
        webPreferences: {
            nodeIntegration: false,
            contextIsolation: true,
            preload: path.join(__dirname, 'preload.js')
        },
        titleBarStyle: 'hiddenInset',
        backgroundColor: '#0a0a0f'
    });

    mainWindow.loadFile(path.join(__dirname, '../renderer/index.html'));
}

app.whenReady().then(createWindow);

app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
        app.quit();
    }
});

app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
        createWindow();
    }
});

// IPC Handlers

// Select video file
ipcMain.handle('select-video', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
        properties: ['openFile'],
        filters: [
            { name: 'Videos', extensions: ['mov', 'mp4', 'avi', 'mkv', 'webm'] }
        ]
    });
    return result.filePaths[0] || null;
});

// Select output directory
ipcMain.handle('select-output-dir', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
        properties: ['openDirectory', 'createDirectory']
    });
    return result.filePaths[0] || null;
});

// Get analyzer path
function getAnalyzerPath() {
    // Navigate from webapp to analyzer
    return path.join(__dirname, '..', '..', '..', 'analyzer');
}

// Generate session
ipcMain.handle('generate-session', async (event, options) => {
    return new Promise((resolve, reject) => {
        const analyzerPath = getAnalyzerPath();
        const venvPython = path.join(analyzerPath, 'venv', 'bin', 'python');
        
        let args = ['-m', 'analyzer.cli'];
        let outputPath = options.outputPath || path.join(analyzerPath, '..', 'output', `session-${Date.now()}.json`);
        
        // Build command based on mode
        if (options.mode === 'video-only' || options.mode === 'video-extend') {
            if (options.mode === 'video-extend') {
                args.push('extend-video');
                args.push('-v', options.videoPath);
                args.push('-o', outputPath);
                args.push('-d', String(options.duration || 1));
                args.push('-V', String(options.variation || 0.3));
            } else {
                args.push('analyze-vlm');
                args.push('-i', options.videoPath);
                args.push('-o', outputPath);
            }
            
            if (options.provider) {
                args.push('-p', options.provider);
            }
        } else if (options.mode === 'prompt-only') {
            args.push('from-prompt');
            args.push('-p', options.prompt);
            args.push('-o', outputPath);
            args.push('-n', options.appName || 'Generated Workflow');
            args.push('-i', String(options.iterations || 3));
            
            if (options.llmStructure) {
                args.push('--llm-structure');
            }
        }
        
        // Add API key if provided
        if (options.geminiKey) {
            args.push('-k', options.geminiKey);
        }
        
        // Generate app if requested
        if (options.generateApp) {
            args.push('-g');
        }
        
        console.log('Running:', venvPython, args.join(' '));
        
        const process = spawn(venvPython, args, {
            cwd: analyzerPath,
            env: { ...process.env, PYTHONUNBUFFERED: '1' }
        });
        
        let output = '';
        let error = '';
        
        process.stdout.on('data', (data) => {
            const text = data.toString();
            output += text;
            mainWindow.webContents.send('generation-progress', { type: 'stdout', data: text });
        });
        
        process.stderr.on('data', (data) => {
            const text = data.toString();
            error += text;
            mainWindow.webContents.send('generation-progress', { type: 'stderr', data: text });
        });
        
        process.on('close', (code) => {
            if (code === 0) {
                resolve({ success: true, output, outputPath });
            } else {
                reject(new Error(`Process exited with code ${code}: ${error}`));
            }
        });
        
        process.on('error', (err) => {
            reject(err);
        });
    });
});

// Check dependencies
ipcMain.handle('check-dependencies', async () => {
    const analyzerPath = getAnalyzerPath();
    const venvPath = path.join(analyzerPath, 'venv');
    
    const checks = {
        venv: fs.existsSync(venvPath),
        geminiKey: !!process.env.GEMINI_API_KEY,
        ollamaRunning: false
    };
    
    // Check Ollama
    try {
        const http = require('http');
        await new Promise((resolve, reject) => {
            const req = http.get('http://localhost:11434/api/tags', (res) => {
                checks.ollamaRunning = res.statusCode === 200;
                resolve();
            });
            req.on('error', () => resolve());
            req.setTimeout(2000, () => { req.destroy(); resolve(); });
        });
    } catch (e) {
        // Ollama not running
    }
    
    return checks;
});
