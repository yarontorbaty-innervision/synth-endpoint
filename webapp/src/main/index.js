const { app, BrowserWindow, ipcMain, dialog, shell } = require('electron');
const path = require('path');
const { spawn, exec } = require('child_process');
const fs = require('fs');
const https = require('https');
const http = require('http');

const isWin = process.platform === 'win32';
const pathSep = isWin ? ';' : ':';

let mainWindow;

function createWindow() {
    const windowOptions = {
        width: 1400,
        height: 900,
        minWidth: 1000,
        minHeight: 700,
        webPreferences: {
            nodeIntegration: false,
            contextIsolation: true,
            preload: path.join(__dirname, 'preload.js')
        },
        backgroundColor: '#0a0a0f'
    };

    // hiddenInset titlebar is macOS-only
    if (process.platform === 'darwin') {
        windowOptions.titleBarStyle = 'hiddenInset';
    }

    mainWindow = new BrowserWindow(windowOptions);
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

// ============================================
// Utility Functions
// ============================================

function getProjectRoot() {
    // In development: webapp/src/main/index.js -> go up to synth-endpoint
    // In packaged app: use bundled resources or env var
    
    if (app.isPackaged) {
        // Check environment variable first (override)
        if (process.env.SYNTH_PROJECT_PATH) {
            return process.env.SYNTH_PROJECT_PATH;
        }
        
        // Use bundled resources
        return process.resourcesPath;
    }
    
    // Development mode: relative to source
    return path.join(__dirname, '..', '..', '..');
}

function getBundledPythonPath() {
    // In packaged app: use bundled Python
    if (app.isPackaged) {
        const bundledPython = isWin
            ? path.join(process.resourcesPath, 'python', 'python.exe')
            : path.join(process.resourcesPath, 'python', 'bin', 'python3');
        if (fs.existsSync(bundledPython)) {
            return bundledPython;
        }
    }
    return null;
}

function getBundledNodePath() {
    // In packaged app: use bundled Node.js
    if (app.isPackaged) {
        const bundledNode = isWin
            ? path.join(process.resourcesPath, 'node', 'node.exe')
            : path.join(process.resourcesPath, 'node', 'bin', 'node');
        if (fs.existsSync(bundledNode)) {
            return bundledNode;
        }
    }
    return null;
}

function getBundledNpmPath() {
    // In packaged app: use bundled npm
    if (app.isPackaged) {
        const bundledNpm = isWin
            ? path.join(process.resourcesPath, 'node', 'npm.cmd')
            : path.join(process.resourcesPath, 'node', 'bin', 'npm');
        if (fs.existsSync(bundledNpm)) {
            return bundledNpm;
        }
    }
    return null;
}

function getBundledNodeBinDir() {
    // Returns the directory containing node/npm binaries
    if (app.isPackaged) {
        return isWin
            ? path.join(process.resourcesPath, 'node')
            : path.join(process.resourcesPath, 'node', 'bin');
    }
    const devDir = isWin
        ? path.join(__dirname, '..', '..', '..', 'node-bundle', 'node')
        : path.join(__dirname, '..', '..', '..', 'node-bundle', 'node', 'bin');
    return devDir;
}

function getAppTemplatePath() {
    // Pre-installed node_modules template for app generation
    if (app.isPackaged) {
        const templatePath = path.join(process.resourcesPath, 'app-template');
        if (fs.existsSync(templatePath)) {
            return templatePath;
        }
    }
    return null;
}

function getAnalyzerPath() {
    if (app.isPackaged) {
        // Use bundled analyzer
        return path.join(process.resourcesPath, 'analyzer');
    }
    return path.join(getProjectRoot(), 'analyzer');
}

function getOutputPath() {
    if (app.isPackaged) {
        // Use user's Documents folder for output
        const homeDir = require('os').homedir();
        return path.join(homeDir, 'Documents', 'SynthEndpoint', 'output');
    }
    return path.join(getProjectRoot(), 'output');
}

function getPythonPath() {
    // Try bundled Python first
    const bundled = getBundledPythonPath();
    if (bundled) {
        return bundled;
    }
    
    // Fall back to venv Python (platform-aware paths)
    const venvPython = isWin
        ? path.join(getAnalyzerPath(), 'venv', 'Scripts', 'python.exe')
        : path.join(getAnalyzerPath(), 'venv', 'bin', 'python');
    if (fs.existsSync(venvPython)) {
        return venvPython;
    }
    
    // Last resort: system Python
    return isWin ? 'python' : 'python3';
}

function sendProgress(type, data) {
    if (mainWindow && mainWindow.webContents) {
        mainWindow.webContents.send('generation-progress', { type, data });
    }
}

// ============================================
// File Selection Handlers
// ============================================

ipcMain.handle('select-video', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
        properties: ['openFile'],
        filters: [
            { name: 'Videos', extensions: ['mov', 'mp4', 'avi', 'mkv', 'webm'] }
        ]
    });
    return result.filePaths[0] || null;
});

ipcMain.handle('select-output-dir', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
        properties: ['openDirectory', 'createDirectory']
    });
    return result.filePaths[0] || null;
});

// ============================================
// Session Generation
// ============================================

ipcMain.handle('generate-session', async (event, options) => {
    return new Promise((resolve, reject) => {
        const analyzerPath = getAnalyzerPath();
        const pythonPath = getPythonPath();
        
        const timestamp = Date.now();
        const sessionName = (options.appName || 'session').toLowerCase().replace(/[^a-z0-9]/g, '-');
        const outputDir = path.join(getOutputPath(), `${sessionName}-${timestamp}`);
        const outputPath = path.join(outputDir, 'workflow.json');
        
        // Create output directory
        fs.mkdirSync(outputDir, { recursive: true });
        
        let args = ['-m', 'analyzer.cli'];
        
        // Create frames directory for video modes
        const framesDir = path.join(outputDir, 'frames');
        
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
            
            // Add FPS option
            if (options.videoFps) {
                args.push('--fps', String(options.videoFps));
            }
            
            // Save frames if requested
            if (options.saveFrames) {
                fs.mkdirSync(framesDir, { recursive: true });
                args.push('--save-frames', framesDir);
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
            
            // Pass the style option
            if (options.softwareStyle) {
                args.push('-s', options.softwareStyle);
            }
            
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
            args.push('-a', path.join(outputDir, 'app'));
        }
        
        console.log('Running:', pythonPath, args.join(' '));
        sendProgress('stdout', `📂 Output directory: ${outputDir}\n`);
        sendProgress('stdout', `🐍 Python: ${pythonPath}\n`);
        
        // Check if Python exists (only for absolute paths)
        if (pythonPath !== 'python3' && !fs.existsSync(pythonPath)) {
            sendProgress('stderr', `❌ Python not found at: ${pythonPath}\n`);
            sendProgress('stderr', `\n💡 To fix this:\n`);
            if (app.isPackaged) {
                sendProgress('stderr', `   The bundled Python is missing. Please reinstall the app.\n`);
            } else {
                sendProgress('stderr', `   Run: cd analyzer && python3 -m venv venv && pip install -r requirements.txt\n`);
            }
            reject(new Error(`Python not found at ${pythonPath}`));
            return;
        }
        
        // Get bundled Node.js path for app generation (platform-aware)
        const bundledNodeBin = getBundledNodeBinDir();
        
        // Add bundled Node.js to PATH so npm can find node
        const enhancedPath = fs.existsSync(bundledNodeBin)
            ? `${bundledNodeBin}${pathSep}${process.env.PATH}`
            : process.env.PATH;
        
        const npmName = isWin ? 'npm.cmd' : 'npm';
        const bundledNodeDir = app.isPackaged
            ? path.join(process.resourcesPath, 'node')
            : path.join(__dirname, '..', '..', '..', 'node-bundle', 'node');
        
        const childProcess = spawn(pythonPath, args, {
            cwd: analyzerPath,
            env: { 
                ...process.env, 
                PATH: enhancedPath,  // Include bundled Node.js in PATH
                PYTHONUNBUFFERED: '1',
                PYTHONPATH: analyzerPath,  // Add analyzer to Python path
                SYNTH_NODE_PATH: bundledNodeDir,  // Pass bundled Node.js path
                SYNTH_NPM_PATH: path.join(bundledNodeBin, npmName)  // Direct npm path
            }
        });
        
        let output = '';
        let errorOutput = '';
        
        childProcess.stdout.on('data', (data) => {
            const text = data.toString();
            output += text;
            sendProgress('stdout', text);
        });
        
        childProcess.stderr.on('data', (data) => {
            const text = data.toString();
            errorOutput += text;
            sendProgress('stderr', text);
        });
        
        childProcess.on('close', (code) => {
            if (code === 0) {
                resolve({ 
                    success: true, 
                    output, 
                    outputPath,
                    outputDir,
                    appPath: options.generateApp ? path.join(outputDir, 'app') : null,
                    framesPath: options.saveFrames ? framesDir : null
                });
            } else {
                reject(new Error(`Process exited with code ${code}: ${errorOutput}`));
            }
        });
        
        childProcess.on('error', (err) => {
            reject(err);
        });
    });
});

// ============================================
// Download Handlers
// ============================================

// Save workflow JSON to user-selected location
ipcMain.handle('download-workflow', async (event, workflowPath) => {
    const result = await dialog.showSaveDialog(mainWindow, {
        title: 'Save Workflow JSON',
        defaultPath: 'workflow.json',
        filters: [
            { name: 'JSON Files', extensions: ['json'] }
        ]
    });
    
    if (result.canceled || !result.filePath) {
        return { success: false, canceled: true };
    }
    
    try {
        fs.copyFileSync(workflowPath, result.filePath);
        return { success: true, path: result.filePath };
    } catch (error) {
        return { success: false, error: error.message };
    }
});

// Bundle orchestrator into standalone executable
async function bundleOrchestrator(appPath, sendProgress) {
    const orchestratorDir = path.join(appPath, 'orchestrator');
    const scriptPath = path.join(orchestratorDir, 'orchestrator_bundle.py');
    
    if (!fs.existsSync(scriptPath)) {
        sendProgress('stdout', '   ⚠️  No orchestrator script found, skipping bundle\n');
        return false;
    }
    
    sendProgress('stdout', '🔧 Bundling orchestrator executable...\n');
    
    const exeName = process.platform === 'win32' ? 'orchestrator.exe' : 'orchestrator';
    
    return new Promise((resolve) => {
        const pyinstaller = spawn('pyinstaller', [
            '--onefile',
            '--clean',
            '--noconfirm',
            '--distpath', orchestratorDir,
            '--workpath', path.join(orchestratorDir, 'build'),
            '--specpath', path.join(orchestratorDir, 'build'),
            '--name', exeName.replace('.exe', ''),
            scriptPath
        ], { cwd: orchestratorDir });
        
        pyinstaller.stdout.on('data', (data) => sendProgress('stdout', data.toString()));
        pyinstaller.stderr.on('data', (data) => sendProgress('stderr', data.toString()));
        
        pyinstaller.on('close', (code) => {
            const exePath = path.join(orchestratorDir, exeName);
            if (code === 0 && fs.existsSync(exePath)) {
                sendProgress('stdout', `   ✓ Bundled: ${exePath}\n`);
                // Clean up build artifacts
                const buildDir = path.join(orchestratorDir, 'build');
                if (fs.existsSync(buildDir)) {
                    fs.rmSync(buildDir, { recursive: true });
                }
                resolve(true);
            } else {
                sendProgress('stdout', '   ⚠️  Orchestrator bundling failed (Python script still available)\n');
                resolve(false);
            }
        });
        
        pyinstaller.on('error', () => {
            sendProgress('stdout', '   ⚠️  PyInstaller not found. Install with: pip install pyinstaller\n');
            resolve(false);
        });
    });
}

// Copy node_modules from template if using bundled Node
async function copyNodeModulesFromTemplate(appPath, sendProgress) {
    const templatePath = getAppTemplatePath();
    if (!templatePath) {
        return false;  // Not using bundled Node, will use system npm
    }
    
    const sourceModules = path.join(templatePath, 'node_modules');
    const targetModules = path.join(appPath, 'node_modules');
    
    if (!fs.existsSync(sourceModules)) {
        sendProgress('stdout', '   ⚠️  No pre-installed node_modules found\n');
        return false;
    }
    
    sendProgress('stdout', '   📦 Copying pre-installed dependencies...\n');
    
    // Use fs.cpSync for cross-platform recursive copy
    try {
        fs.cpSync(sourceModules, targetModules, { recursive: true });
        sendProgress('stdout', '   ✓ Dependencies copied\n');
        return true;
    } catch (err) {
        sendProgress('stdout', `   ⚠️  Copy failed: ${err.message}, will try npm install\n`);
        return false;
    }
}

// Get npm command - either bundled or system
function getNpmCommand() {
    const bundledNpm = getBundledNpmPath();
    if (bundledNpm) {
        return bundledNpm;
    }
    return 'npm';
}

// Package Electron app for distribution
ipcMain.handle('package-app', async (event, { appPath, platform }) => {
    return new Promise(async (resolve, reject) => {
        sendProgress('stdout', `\n📦 Packaging app for ${platform}...\n`);
        
        const npmCmd = getNpmCommand();
        const usingBundledNode = !!getBundledNodePath();
        
        // Get bundled Node.js path and add to PATH (platform-aware)
        const pkgBundledNodeBin = getBundledNodeBinDir();
        const enhancedEnv = {
            ...process.env,
            PATH: fs.existsSync(pkgBundledNodeBin) 
                ? `${pkgBundledNodeBin}${pathSep}${process.env.PATH}` 
                : process.env.PATH
        };
        
        if (usingBundledNode) {
            sendProgress('stdout', `   Using bundled Node.js/npm\n`);
        } else {
            sendProgress('stdout', `   Using system npm: ${npmCmd}\n`);
        }
        
        // First, bundle the orchestrator
        await bundleOrchestrator(appPath, sendProgress);
        
        // Create a simple package script
        const packageJson = path.join(appPath, 'package.json');
        
        if (!fs.existsSync(packageJson)) {
            reject(new Error('No package.json found in app directory'));
            return;
        }
        
        // Read and update package.json with build config
        const pkg = JSON.parse(fs.readFileSync(packageJson, 'utf8'));
        pkg.build = {
            appId: `com.innervision.synth.${pkg.name || 'app'}`,
            productName: pkg.name || 'Synth App',
            directories: {
                output: 'dist'
            },
            mac: {
                category: 'public.app-category.business',
                target: ['dmg', 'zip']
            },
            win: {
                target: ['nsis', 'portable']
            },
            // Include orchestrator in the package
            extraResources: [
                {
                    from: 'orchestrator',
                    to: 'orchestrator',
                    filter: ['**/*', '!build/**', '!*.spec']
                }
            ]
        };
        
        // Add build scripts
        pkg.scripts = pkg.scripts || {};
        pkg.scripts['build:mac'] = 'electron-builder --mac';
        pkg.scripts['build:win'] = 'electron-builder --win';
        pkg.scripts['build'] = 'electron-builder';
        
        // Add electron-builder as dev dependency
        pkg.devDependencies = pkg.devDependencies || {};
        pkg.devDependencies['electron-builder'] = '^24.0.0';
        
        fs.writeFileSync(packageJson, JSON.stringify(pkg, null, 2));
        
        // Try to copy pre-installed node_modules first (faster)
        const copiedModules = await copyNodeModulesFromTemplate(appPath, sendProgress);
        
        if (!copiedModules) {
            // Fall back to npm install
            sendProgress('stdout', 'Installing dependencies with npm...\n');
            
            try {
                await new Promise((resolveInstall, rejectInstall) => {
                    const install = spawn(npmCmd, ['install'], { 
                        cwd: appPath,
                        env: enhancedEnv,
                        shell: isWin  // Required on Windows for .cmd files
                    });
                    
                    install.stdout.on('data', (data) => sendProgress('stdout', data.toString()));
                    install.stderr.on('data', (data) => sendProgress('stderr', data.toString()));
                    
                    install.on('close', (code) => {
                        if (code === 0) {
                            resolveInstall();
                        } else {
                            rejectInstall(new Error('npm install failed'));
                        }
                    });
                    
                    install.on('error', (err) => {
                        rejectInstall(new Error(`npm not found: ${err.message}. Install Node.js or run the full build.`));
                    });
                });
            } catch (err) {
                reject(err);
                return;
            }
        }
        
        sendProgress('stdout', `\nBuilding for ${platform}...\n`);
        
        // Build using npm run
        const buildScript = platform === 'mac' ? 'build:mac' : 'build:win';
        const build = spawn(npmCmd, ['run', buildScript], { 
            cwd: appPath,
            env: enhancedEnv,
            shell: isWin  // Required on Windows for .cmd files
        });
        
        build.stdout.on('data', (data) => sendProgress('stdout', data.toString()));
        build.stderr.on('data', (data) => sendProgress('stderr', data.toString()));
        
        build.on('close', (buildCode) => {
            if (buildCode === 0) {
                const distPath = path.join(appPath, 'dist');
                resolve({ success: true, distPath });
            } else {
                reject(new Error('Build failed'));
            }
        });
        
        build.on('error', (err) => {
            reject(new Error(`Build failed: ${err.message}`));
        });
    });
});

// Open folder in Finder/Explorer
ipcMain.handle('open-folder', async (event, folderPath) => {
    shell.openPath(folderPath);
    return { success: true };
});

// ============================================
// AWS Deployment
// ============================================

ipcMain.handle('deploy-to-aws', async (event, options) => {
    return new Promise((resolve, reject) => {
        const { appPath, awsConfig } = options;
        
        sendProgress('stdout', '\n☁️  Starting AWS deployment...\n');
        
        // AWS deployment uses bash scripts - not supported on Windows yet
        if (isWin) {
            reject(new Error('AWS deployment from Windows is not yet supported. Use AWS CLI directly or deploy from macOS/Linux.'));
            return;
        }
        
        // Check AWS CLI
        const awsCheck = spawn('aws', ['--version']);
        
        awsCheck.on('error', () => {
            reject(new Error('AWS CLI not installed. Please install it from https://aws.amazon.com/cli/'));
        });
        
        awsCheck.on('close', (code) => {
            if (code !== 0) {
                reject(new Error('AWS CLI not configured. Run: aws configure'));
                return;
            }
            
            sendProgress('stdout', '✓ AWS CLI found\n');
            
            // Create deployment script
            const deployScript = `#!/bin/bash
set -e

APP_PATH="${appPath}"
INSTANCE_TYPE="${awsConfig.instanceType || 't3.medium'}"
REGION="${awsConfig.region || 'us-east-1'}"
KEY_NAME="${awsConfig.keyName || 'synth-endpoint-key'}"

echo "Creating EC2 instance..."

# Get latest Amazon Linux 2 AMI
AMI_ID=$(aws ec2 describe-images \\
    --owners amazon \\
    --filters "Name=name,Values=amzn2-ami-hvm-*-x86_64-gp2" \\
    --query 'sort_by(Images, &CreationDate)[-1].ImageId' \\
    --output text \\
    --region $REGION)

echo "Using AMI: $AMI_ID"

# Create security group if needed
SG_ID=$(aws ec2 describe-security-groups \\
    --filters "Name=group-name,Values=synth-endpoint-sg" \\
    --query 'SecurityGroups[0].GroupId' \\
    --output text \\
    --region $REGION 2>/dev/null || echo "")

if [ "$SG_ID" == "None" ] || [ -z "$SG_ID" ]; then
    echo "Creating security group..."
    SG_ID=$(aws ec2 create-security-group \\
        --group-name synth-endpoint-sg \\
        --description "Synth Endpoint Security Group" \\
        --region $REGION \\
        --output text)
    
    aws ec2 authorize-security-group-ingress \\
        --group-id $SG_ID \\
        --protocol tcp \\
        --port 22 \\
        --cidr 0.0.0.0/0 \\
        --region $REGION
    
    aws ec2 authorize-security-group-ingress \\
        --group-id $SG_ID \\
        --protocol tcp \\
        --port 3456 \\
        --cidr 0.0.0.0/0 \\
        --region $REGION
fi

echo "Security Group: $SG_ID"

# Launch instance
INSTANCE_ID=$(aws ec2 run-instances \\
    --image-id $AMI_ID \\
    --instance-type $INSTANCE_TYPE \\
    --key-name $KEY_NAME \\
    --security-group-ids $SG_ID \\
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=SynthEndpoint-$(date +%Y%m%d-%H%M%S)}]" \\
    --region $REGION \\
    --query 'Instances[0].InstanceId' \\
    --output text)

echo "Instance ID: $INSTANCE_ID"
echo "Waiting for instance to be running..."

aws ec2 wait instance-running --instance-ids $INSTANCE_ID --region $REGION

PUBLIC_IP=$(aws ec2 describe-instances \\
    --instance-ids $INSTANCE_ID \\
    --query 'Reservations[0].Instances[0].PublicIpAddress' \\
    --output text \\
    --region $REGION)

echo "Instance Public IP: $PUBLIC_IP"
echo ""
echo "============================================"
echo "AWS Deployment Complete!"
echo "============================================"
echo "Instance ID: $INSTANCE_ID"
echo "Public IP: $PUBLIC_IP"
echo ""
echo "To connect: ssh -i ~/.ssh/$KEY_NAME.pem ec2-user@$PUBLIC_IP"
echo ""
`;
            
            const scriptPath = path.join(appPath, 'deploy-aws.sh');
            fs.writeFileSync(scriptPath, deployScript);
            fs.chmodSync(scriptPath, '755');
            
            sendProgress('stdout', 'Running deployment script...\n\n');
            
            const deploy = spawn('bash', [scriptPath], {
                env: { ...process.env }
            });
            
            let instanceInfo = {};
            
            deploy.stdout.on('data', (data) => {
                const text = data.toString();
                sendProgress('stdout', text);
                
                // Parse instance info
                if (text.includes('Instance ID:')) {
                    const match = text.match(/Instance ID: (i-[a-z0-9]+)/);
                    if (match) instanceInfo.instanceId = match[1];
                }
                if (text.includes('Public IP:')) {
                    const match = text.match(/Public IP: ([0-9.]+)/);
                    if (match) instanceInfo.publicIp = match[1];
                }
            });
            
            deploy.stderr.on('data', (data) => {
                sendProgress('stderr', data.toString());
            });
            
            deploy.on('close', (code) => {
                if (code === 0) {
                    resolve({ success: true, ...instanceInfo });
                } else {
                    reject(new Error('AWS deployment failed'));
                }
            });
        });
    });
});

// Get AWS configuration
ipcMain.handle('get-aws-config', async () => {
    return new Promise((resolve) => {
        exec('aws configure list', (error, stdout) => {
            if (error) {
                resolve({ configured: false });
                return;
            }
            
            const hasAccessKey = stdout.includes('access_key') && !stdout.includes('<not set>');
            resolve({ configured: hasAccessKey });
        });
    });
});

// ============================================
// Dependency Check
// ============================================

ipcMain.handle('check-dependencies', async () => {
    const analyzerPath = getAnalyzerPath();
    const venvPath = path.join(analyzerPath, 'venv');
    
    const checks = {
        venv: fs.existsSync(venvPath),
        geminiKey: !!process.env.GEMINI_API_KEY,
        ollamaRunning: false,
        awsConfigured: false
    };
    
    // Check Ollama
    try {
        await new Promise((resolve) => {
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
    
    // Check AWS
    try {
        await new Promise((resolve) => {
            exec('aws sts get-caller-identity', (error) => {
                checks.awsConfigured = !error;
                resolve();
            });
        });
    } catch (e) {
        // AWS not configured
    }
    
    return checks;
});

// ============================================
// Run Packaged App (24/7 Mode)
// ============================================

ipcMain.handle('run-packaged-app', async (event, { distPath, loop, verify, distractions }) => {
    return new Promise((resolve, reject) => {
        sendProgress('stdout', `\n🚀 Launching packaged app from: ${distPath}\n`);
        
        const distContents = fs.readdirSync(distPath);
        
        if (isWin) {
            // Windows: find .exe in dist folder
            const exeFiles = distContents.filter(f => f.endsWith('.exe') && !f.includes('Uninstall'));
            
            if (exeFiles.length === 0) {
                reject(new Error('No .exe found in dist folder'));
                return;
            }
            
            const exePath = path.join(distPath, exeFiles[0]);
            sendProgress('stdout', `   📱 Executable: ${exeFiles[0]}\n`);
            
            // Launch the app
            const openProcess = spawn(exePath, [], { detached: true, stdio: 'ignore' });
            openProcess.unref();
            
            sendProgress('stdout', `   ✅ App launched! Use the Play button in the app to start.\n`);
            sendProgress('stdout', `   💡 Enable "Loop" checkbox for continuous playback.\n`);
            
            setTimeout(() => {
                resolve({ success: true, appPath: exePath });
            }, 2000);
            
            openProcess.on('error', (err) => {
                reject(new Error(`Failed to launch app: ${err.message}`));
            });
        } else {
            // macOS: find .app bundle in dist folder
            const macFolder = distContents.find(f => f.includes('mac'));
            
            if (!macFolder) {
                reject(new Error('No macOS build found in dist folder'));
                return;
            }
            
            const macPath = path.join(distPath, macFolder);
            const apps = fs.readdirSync(macPath).filter(f => f.endsWith('.app'));
            
            if (apps.length === 0) {
                reject(new Error('No .app bundle found'));
                return;
            }
            
            const appBundle = path.join(macPath, apps[0]);
            sendProgress('stdout', `   📱 App bundle: ${apps[0]}\n`);
            
            // Launch the app
            const openProcess = spawn('open', ['-a', appBundle, '--wait']);
            
            sendProgress('stdout', `   ✅ App launched! Use the Play button in the app to start.\n`);
            sendProgress('stdout', `   💡 Enable "Loop" checkbox for continuous playback.\n`);
            
            setTimeout(() => {
                resolve({ success: true, appPath: appBundle });
            }, 2000);
            
            openProcess.on('error', (err) => {
                reject(new Error(`Failed to launch app: ${err.message}`));
            });
        }
    });
});

// ============================================
// Recent Sessions
// ============================================

ipcMain.handle('get-recent-sessions', async () => {
    const outputDir = getOutputPath();
    
    if (!fs.existsSync(outputDir)) {
        return [];
    }
    
    const sessions = [];
    const dirs = fs.readdirSync(outputDir, { withFileTypes: true });
    
    for (const dir of dirs) {
        if (dir.isDirectory()) {
            const workflowPath = path.join(outputDir, dir.name, 'workflow.json');
            if (fs.existsSync(workflowPath)) {
                try {
                    const workflow = JSON.parse(fs.readFileSync(workflowPath, 'utf8'));
                    const stat = fs.statSync(workflowPath);
                    sessions.push({
                        name: workflow.name || dir.name,
                        path: path.join(outputDir, dir.name),
                        workflowPath,
                        createdAt: stat.mtime,
                        screens: workflow.screens?.length || 0,
                        actions: workflow.actions?.length || 0
                    });
                } catch (e) {
                    // Skip invalid files
                }
            }
        }
    }
    
    // Sort by creation date, newest first
    sessions.sort((a, b) => new Date(b.createdAt) - new Date(a.createdAt));
    
    return sessions.slice(0, 20); // Return last 20
});
