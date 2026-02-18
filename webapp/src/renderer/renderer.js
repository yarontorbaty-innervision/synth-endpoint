/**
 * Synth Endpoint Studio - Renderer Process
 */

// State
const state = {
    mode: 'prompt-only',
    business: 'restaurant',
    style: 'win2k',
    workflow: 'payment',
    videoPath: null,
    videoFps: 1,
    saveFrames: true,
    isGenerating: false,
    lastResult: null,
    // 24/7 mode
    continuousMode: false,
    continuousCount: 0
};

// DOM Elements
const elements = {
    // Sections
    navItems: document.querySelectorAll('.nav-item'),
    sections: document.querySelectorAll('.section'),
    
    // Mode
    modeCards: document.querySelectorAll('.mode-card'),
    promptSection: document.getElementById('prompt-section'),
    videoSection: document.getElementById('video-section'),
    durationSection: document.getElementById('duration-section'),
    
    // Presets
    businessChips: document.querySelectorAll('#business-presets .chip'),
    styleChips: document.querySelectorAll('#style-presets .chip'),
    workflowChips: document.querySelectorAll('#workflow-presets .chip'),
    durationBtns: document.querySelectorAll('.duration-btn'),
    
    // Form inputs
    customPrompt: document.getElementById('custom-prompt'),
    appName: document.getElementById('app-name'),
    iterations: document.getElementById('iterations'),
    llmStructure: document.getElementById('llm-structure'),
    duration: document.getElementById('duration'),
    variation: document.getElementById('variation'),
    provider: document.getElementById('provider'),
    geminiKey: document.getElementById('gemini-key'),
    generateApp: document.getElementById('generate-app'),
    
    // Video
    videoDrop: document.getElementById('video-drop'),
    videoInput: document.getElementById('video-input'),
    selectedVideo: document.getElementById('selected-video'),
    videoFps: document.getElementById('video-fps'),
    saveFrames: document.getElementById('save-frames'),
    
    // Actions
    generateBtn: document.getElementById('generate-btn'),
    continuousBtn: document.getElementById('continuous-btn'),
    stopContinuousBtn: document.getElementById('stop-continuous-btn'),
    progressSection: document.getElementById('progress-section'),
    progressFill: document.querySelector('.progress-fill'),
    console: document.getElementById('console'),
    
    // Results
    resultsSection: document.getElementById('results-section'),
    resultScreens: document.getElementById('result-screens'),
    resultActions: document.getElementById('result-actions'),
    resultDuration: document.getElementById('result-duration'),
    downloadJson: document.getElementById('download-json'),
    openFolder: document.getElementById('open-folder'),
    packageMac: document.getElementById('package-mac'),
    packageWin: document.getElementById('package-win'),
    deployAws: document.getElementById('deploy-aws'),
    
    // AWS Modal
    awsModal: document.getElementById('aws-modal'),
    awsModalClose: document.getElementById('aws-modal-close'),
    awsCancel: document.getElementById('aws-cancel'),
    awsDeploy: document.getElementById('aws-deploy'),
    awsRegion: document.getElementById('aws-region'),
    awsInstance: document.getElementById('aws-instance'),
    awsKey: document.getElementById('aws-key'),
    
    // Status
    status: document.getElementById('status'),
    statusText: document.querySelector('.status-text'),
    historyList: document.getElementById('history-list')
};

// ============================================
// Navigation
// ============================================

elements.navItems.forEach(item => {
    item.addEventListener('click', () => {
        const section = item.dataset.section;
        
        // Update nav
        elements.navItems.forEach(n => n.classList.remove('active'));
        item.classList.add('active');
        
        // Update sections
        elements.sections.forEach(s => s.classList.remove('active'));
        document.getElementById(`section-${section}`).classList.add('active');
        
        // Load history if needed
        if (section === 'history') {
            loadHistory();
        }
    });
});

// ============================================
// Mode Selection
// ============================================

elements.modeCards.forEach(card => {
    card.addEventListener('click', () => {
        const mode = card.dataset.mode;
        state.mode = mode;
        
        // Update UI
        elements.modeCards.forEach(c => c.classList.remove('active'));
        card.classList.add('active');
        
        // Show/hide sections based on mode
        elements.promptSection.classList.toggle('hidden', mode === 'video-only');
        elements.videoSection.classList.toggle('hidden', mode === 'prompt-only');
    });
});

// ============================================
// Preset Selection
// ============================================

function setupChipSelection(chips, stateKey, callback) {
    chips.forEach(chip => {
        chip.addEventListener('click', () => {
            chips.forEach(c => c.classList.remove('active'));
            chip.classList.add('active');
            state[stateKey] = chip.dataset[stateKey];
            if (callback) callback();
        });
    });
}

setupChipSelection(elements.businessChips, 'business', updatePromptFromPresets);
setupChipSelection(elements.styleChips, 'style', updatePromptFromPresets);
setupChipSelection(elements.workflowChips, 'workflow', updatePromptFromPresets);

function updatePromptFromPresets() {
    const prompt = window.buildPromptFromPresets(state.business, state.style, state.workflow);
    elements.customPrompt.value = prompt;
    
    // Update app name based on selections
    const businessName = PRESETS.business[state.business]?.name || '';
    const workflowName = PRESETS.workflow[state.workflow]?.name || '';
    elements.appName.value = `${businessName} - ${workflowName}`;
}

// Initialize prompt
updatePromptFromPresets();

// Duration preset buttons
elements.durationBtns.forEach(btn => {
    btn.addEventListener('click', () => {
        elements.durationBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        elements.duration.value = btn.dataset.hours;
    });
});

// Sync duration input with buttons
elements.duration.addEventListener('change', () => {
    const val = parseFloat(elements.duration.value);
    elements.durationBtns.forEach(btn => {
        btn.classList.toggle('active', parseFloat(btn.dataset.hours) === val);
    });
});

// ============================================
// Video Selection
// ============================================

elements.videoDrop.addEventListener('click', async () => {
    const path = await window.synth.selectVideo();
    if (path) {
        selectVideo(path);
    }
});

elements.videoDrop.addEventListener('dragover', (e) => {
    e.preventDefault();
    elements.videoDrop.style.borderColor = 'var(--accent-primary)';
});

elements.videoDrop.addEventListener('dragleave', () => {
    elements.videoDrop.style.borderColor = 'var(--border)';
});

elements.videoDrop.addEventListener('drop', (e) => {
    e.preventDefault();
    elements.videoDrop.style.borderColor = 'var(--border)';
    
    const file = e.dataTransfer.files[0];
    if (file && file.type.startsWith('video/')) {
        selectVideo(file.path);
    }
});

function selectVideo(path) {
    state.videoPath = path;
    
    elements.videoDrop.classList.add('hidden');
    elements.selectedVideo.classList.remove('hidden');
    // Handle both Unix (/) and Windows (\) path separators
    const fileName = path.split(/[/\\]/).pop();
    elements.selectedVideo.querySelector('.file-name').textContent = fileName;
}

elements.selectedVideo.querySelector('.file-remove').addEventListener('click', () => {
    state.videoPath = null;
    elements.videoDrop.classList.remove('hidden');
    elements.selectedVideo.classList.add('hidden');
});

// Video FPS and save frames
elements.videoFps?.addEventListener('change', () => {
    state.videoFps = parseFloat(elements.videoFps.value);
});

elements.saveFrames?.addEventListener('change', () => {
    state.saveFrames = elements.saveFrames.checked;
});

// ============================================
// Range Slider Value Display
// ============================================

elements.variation.addEventListener('input', () => {
    elements.variation.nextElementSibling.textContent = `${elements.variation.value}%`;
});

// ============================================
// Generation
// ============================================

elements.generateBtn.addEventListener('click', async () => {
    if (state.isGenerating) return;
    
    // Validate
    if (state.mode !== 'prompt-only' && !state.videoPath) {
        alert('Please select a video file');
        return;
    }
    
    if (state.mode === 'prompt-only' && !elements.customPrompt.value.trim()) {
        alert('Please enter a prompt or select presets');
        return;
    }
    
    // Start generation
    state.isGenerating = true;
    elements.generateBtn.disabled = true;
    elements.generateBtn.innerHTML = '<span class="btn-icon">◌</span> Generating...';
    
    // Show progress, hide results
    elements.progressSection.classList.remove('hidden');
    elements.resultsSection.classList.add('hidden');
    elements.console.innerHTML = '';
    elements.progressFill.classList.add('indeterminate');
    elements.progressFill.style.width = '0%';
    
    try {
        const durationHours = parseFloat(elements.duration.value);
        
        // Calculate iterations from duration
        // Assume ~5 screens average, ~30 seconds per screen = 2.5 min per iteration
        // So iterations = duration_hours * 24
        const calculatedIterations = Math.max(1, Math.ceil(durationHours * 24));
        
        const options = {
            mode: state.mode,
            prompt: elements.customPrompt.value,
            appName: elements.appName.value,
            iterations: calculatedIterations,  // Use calculated iterations based on duration
            llmStructure: elements.llmStructure.checked,
            softwareStyle: state.style,  // Pass the selected UI style
            videoPath: state.videoPath,
            videoFps: state.videoFps,
            saveFrames: state.saveFrames,
            duration: durationHours,
            variation: parseInt(elements.variation.value) / 100,
            provider: elements.provider.value,
            geminiKey: elements.geminiKey.value,
            generateApp: elements.generateApp.checked
        };
        
        appendToConsole('Starting generation...', 'stdout');
        appendToConsole(`Mode: ${options.mode}`, 'stdout');
        appendToConsole(`Duration: ${options.duration} hours (~${calculatedIterations} iterations)`, 'stdout');
        appendToConsole(`Provider: ${options.provider}`, 'stdout');
        
        const result = await window.synth.generateSession(options);
        
        appendToConsole('\n✅ Generation complete!', 'stdout');
        appendToConsole(`Output: ${result.outputPath}`, 'stdout');
        
        // Store result and show results section
        state.lastResult = result;
        showResults(result);
        
    } catch (error) {
        appendToConsole(`\n❌ Error: ${error.message}`, 'stderr');
    } finally {
        state.isGenerating = false;
        elements.generateBtn.disabled = false;
        elements.generateBtn.innerHTML = '<span class="btn-icon">⚡</span> Generate Session';
        elements.progressFill.classList.remove('indeterminate');
        elements.progressFill.style.width = '100%';
    }
});

function showResults(result) {
    elements.resultsSection.classList.remove('hidden');
    
    // Try to read workflow for stats
    try {
        // Stats will be populated from output
        elements.resultScreens.textContent = '-';
        elements.resultActions.textContent = '-';
        elements.resultDuration.textContent = `${elements.duration.value}h`;
    } catch (e) {
        console.error('Could not read workflow stats:', e);
    }
}

// Progress updates
window.synth.onProgress((data) => {
    appendToConsole(data.data, data.type);
});

function appendToConsole(text, type = 'stdout') {
    const line = document.createElement('div');
    line.className = `console-line ${type}`;
    line.textContent = text;
    elements.console.appendChild(line);
    elements.console.scrollTop = elements.console.scrollHeight;
}

// ============================================
// Download & Package Actions
// ============================================

elements.downloadJson.addEventListener('click', async () => {
    if (!state.lastResult?.outputPath) return;
    
    const result = await window.synth.downloadWorkflow(state.lastResult.outputPath);
    if (result.success) {
        appendToConsole(`\n📄 Saved workflow to: ${result.path}`, 'stdout');
    } else if (!result.canceled) {
        appendToConsole(`\n❌ Failed to save: ${result.error}`, 'stderr');
    }
});

elements.openFolder.addEventListener('click', async () => {
    if (!state.lastResult?.outputDir) return;
    await window.synth.openFolder(state.lastResult.outputDir);
});

// Detect current platform for auto-selection
const currentPlatform = window.synth.isWindows ? 'win' : 'mac';

elements.packageMac.addEventListener('click', async () => {
    if (!state.lastResult?.appPath) {
        alert('No app was generated. Enable "Generate Electron app" option.');
        return;
    }
    
    elements.packageMac.disabled = true;
    elements.packageMac.innerHTML = '<span class="btn-icon">◌</span> Building...';
    
    try {
        const result = await window.synth.packageApp({
            appPath: state.lastResult.appPath,
            platform: 'mac'
        });
        
        if (result.success) {
            appendToConsole(`\n🍎 macOS build complete: ${result.distPath}`, 'stdout');
            await window.synth.openFolder(result.distPath);
        }
    } catch (error) {
        appendToConsole(`\n❌ macOS build failed: ${error.message}`, 'stderr');
    } finally {
        elements.packageMac.disabled = false;
        elements.packageMac.innerHTML = '<span class="btn-icon">🍎</span> Build for macOS';
    }
});

elements.packageWin.addEventListener('click', async () => {
    if (!state.lastResult?.appPath) {
        alert('No app was generated. Enable "Generate Electron app" option.');
        return;
    }
    
    elements.packageWin.disabled = true;
    elements.packageWin.innerHTML = '<span class="btn-icon">◌</span> Building...';
    
    try {
        const result = await window.synth.packageApp({
            appPath: state.lastResult.appPath,
            platform: 'win'
        });
        
        if (result.success) {
            appendToConsole(`\n🪟 Windows build complete: ${result.distPath}`, 'stdout');
            await window.synth.openFolder(result.distPath);
        }
    } catch (error) {
        appendToConsole(`\n❌ Windows build failed: ${error.message}`, 'stderr');
    } finally {
        elements.packageWin.disabled = false;
        elements.packageWin.innerHTML = '<span class="btn-icon">🪟</span> Build for Windows';
    }
});

// ============================================
// AWS Deployment
// ============================================

elements.deployAws.addEventListener('click', () => {
    if (!state.lastResult?.appPath) {
        alert('No app was generated. Enable "Generate Electron app" option.');
        return;
    }
    elements.awsModal.classList.remove('hidden');
});

elements.awsModalClose.addEventListener('click', () => {
    elements.awsModal.classList.add('hidden');
});

elements.awsCancel.addEventListener('click', () => {
    elements.awsModal.classList.add('hidden');
});

elements.awsModal.addEventListener('click', (e) => {
    if (e.target === elements.awsModal) {
        elements.awsModal.classList.add('hidden');
    }
});

elements.awsDeploy.addEventListener('click', async () => {
    elements.awsModal.classList.add('hidden');
    
    elements.deployAws.disabled = true;
    elements.deployAws.innerHTML = '<span class="btn-icon">◌</span> Deploying...';
    
    try {
        const result = await window.synth.deployToAws({
            appPath: state.lastResult.appPath,
            awsConfig: {
                region: elements.awsRegion.value,
                instanceType: elements.awsInstance.value,
                keyName: elements.awsKey.value
            }
        });
        
        if (result.success) {
            appendToConsole(`\n☁️ AWS deployment complete!`, 'stdout');
            appendToConsole(`Instance ID: ${result.instanceId}`, 'stdout');
            appendToConsole(`Public IP: ${result.publicIp}`, 'stdout');
        }
    } catch (error) {
        appendToConsole(`\n❌ AWS deployment failed: ${error.message}`, 'stderr');
    } finally {
        elements.deployAws.disabled = false;
        elements.deployAws.innerHTML = '<span class="btn-icon">☁️</span> Deploy to AWS';
    }
});

// ============================================
// History
// ============================================

async function loadHistory() {
    try {
        const sessions = await window.synth.getRecentSessions();
        
        if (sessions.length === 0) {
            elements.historyList.innerHTML = '<p class="empty-state">No generation history yet</p>';
            return;
        }
        
        elements.historyList.innerHTML = sessions.map(session => `
            <div class="history-item" data-path="${session.path}" data-workflow="${session.workflowPath}">
                <div class="history-info">
                    <div class="history-name">${session.name}</div>
                    <div class="history-meta">
                        ${session.screens} screens · ${session.actions} actions · 
                        ${new Date(session.createdAt).toLocaleDateString()}
                    </div>
                </div>
                <div class="history-actions">
                    <button class="history-btn" data-action="open">📂 Open</button>
                    <button class="history-btn" data-action="download">📄 JSON</button>
                </div>
            </div>
        `).join('');
        
        // Add event listeners
        elements.historyList.querySelectorAll('.history-btn').forEach(btn => {
            btn.addEventListener('click', async (e) => {
                const item = e.target.closest('.history-item');
                const action = e.target.dataset.action;
                
                if (action === 'open') {
                    await window.synth.openFolder(item.dataset.path);
                } else if (action === 'download') {
                    await window.synth.downloadWorkflow(item.dataset.workflow);
                }
            });
        });
        
    } catch (error) {
        elements.historyList.innerHTML = '<p class="empty-state">Failed to load history</p>';
    }
}

// ============================================
// Dependency Check
// ============================================

async function checkDependencies() {
    try {
        const deps = await window.synth.checkDependencies();
        
        let statusClass = 'ready';
        let statusText = 'Ready';
        
        if (!deps.venv) {
            statusClass = 'error';
            statusText = 'Python venv missing';
        } else if (!deps.geminiKey && !deps.ollamaRunning) {
            statusClass = '';
            statusText = 'No AI configured';
        }
        
        elements.status.className = `status-indicator ${statusClass}`;
        elements.statusText.textContent = statusText;
        
        // Update settings page
        const ollamaStatus = document.getElementById('ollama-status');
        if (ollamaStatus) {
            ollamaStatus.textContent = deps.ollamaRunning ? '✅ Running' : '❌ Not running';
        }
        
        const awsStatus = document.getElementById('aws-status');
        if (awsStatus) {
            awsStatus.textContent = deps.awsConfigured ? '✅ Configured' : '⚠️ Not configured';
        }
        
    } catch (error) {
        elements.status.className = 'status-indicator error';
        elements.statusText.textContent = 'Error';
    }
}

// Check on load
checkDependencies();

// ============================================
// Keyboard Shortcuts
// ============================================

document.addEventListener('keydown', (e) => {
    // Cmd+Enter to generate
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        elements.generateBtn.click();
    }
    
    // Cmd+1/2/3 for mode selection
    if ((e.metaKey || e.ctrlKey) && ['1', '2', '3'].includes(e.key)) {
        e.preventDefault();
        const index = parseInt(e.key) - 1;
        elements.modeCards[index]?.click();
    }
    
    // Escape to close modal
    if (e.key === 'Escape') {
        elements.awsModal.classList.add('hidden');
    }
});

// ============================================
// Settings Sync
// ============================================

// Sync API key between main form and settings
const settingsGemini = document.getElementById('settings-gemini');
if (settingsGemini) {
    settingsGemini.addEventListener('change', () => {
        elements.geminiKey.value = settingsGemini.value;
    });
    
    elements.geminiKey.addEventListener('change', () => {
        settingsGemini.value = elements.geminiKey.value;
    });
}

// ============================================
// 24/7 Continuous Mode
// ============================================

const BUSINESS_TYPES = ['restaurant', 'medical', 'retail', 'manufacturing', 'finance', 'logistics', 'hospitality', 'legal', 'construction', 'education'];
const STYLE_TYPES = ['dos', 'win31', 'win95', 'win2k', 'sap', 'office', 'web2000', 'modern', 'material', 'terminal'];
const WORKFLOW_TYPES = ['payment', 'inventory', 'customer', 'order', 'invoice', 'hr', 'report', 'scheduling'];

function randomChoice(arr) {
    return arr[Math.floor(Math.random() * arr.length)];
}

async function runContinuousMode() {
    while (state.continuousMode) {
        state.continuousCount++;
        
        // Pick random presets
        const business = randomChoice(BUSINESS_TYPES);
        const style = randomChoice(STYLE_TYPES);
        const workflow = randomChoice(WORKFLOW_TYPES);
        
        // Update UI to show selections
        elements.businessChips.forEach(c => c.classList.toggle('active', c.dataset.business === business));
        elements.styleChips.forEach(c => c.classList.toggle('active', c.dataset.style === style));
        elements.workflowChips.forEach(c => c.classList.toggle('active', c.dataset.workflow === workflow));
        
        state.business = business;
        state.style = style;
        state.workflow = workflow;
        updatePromptFromPresets();
        
        appendToConsole(`\n${'='.repeat(50)}`, 'stdout');
        appendToConsole(`🔄 24/7 MODE - Session #${state.continuousCount}`, 'stdout');
        appendToConsole(`   Business: ${business} | Style: ${style} | Workflow: ${workflow}`, 'stdout');
        appendToConsole(`${'='.repeat(50)}\n`, 'stdout');
        
        try {
            // Generate workflow and app
            const durationHours = parseFloat(elements.duration.value);
            const calculatedIterations = Math.max(1, Math.ceil(durationHours * 24));
            
            const options = {
                mode: 'prompt-only',
                prompt: elements.customPrompt.value,
                appName: elements.appName.value,
                iterations: calculatedIterations,
                llmStructure: true,  // Always use AI structure in 24/7 mode
                softwareStyle: style,
                videoPath: null,
                duration: durationHours,
                variation: parseInt(elements.variation.value) / 100,
                provider: elements.provider.value,
                geminiKey: elements.geminiKey.value,
                generateApp: true  // Always generate app in 24/7 mode
            };
            
            appendToConsole('📝 Generating workflow...', 'stdout');
            const result = await window.synth.generateSession(options);
            
            if (!state.continuousMode) break;  // User stopped
            
            state.lastResult = result;
            appendToConsole(`✅ Generated: ${result.outputPath}`, 'stdout');
            
            // Package the app for current platform
            if (result.appPath) {
                const platformLabel = currentPlatform === 'win' ? 'Windows' : 'macOS';
                appendToConsole(`📦 Packaging ${platformLabel} app...`, 'stdout');
                const packageResult = await window.synth.packageApp({
                    appPath: result.appPath,
                    platform: currentPlatform
                });
                
                if (!state.continuousMode) break;  // User stopped
                
                if (packageResult.success) {
                    appendToConsole(`✅ App packaged: ${packageResult.distPath}`, 'stdout');
                    
                    // Run the packaged app with loop enabled
                    appendToConsole('🚀 Launching app with orchestrator...', 'stdout');
                    const runResult = await window.synth.runPackagedApp({
                        distPath: packageResult.distPath,
                        loop: true,
                        verify: true,
                        distractions: true
                    });
                    
                    if (!state.continuousMode) break;  // User stopped
                    
                    appendToConsole(`✅ Session complete!`, 'stdout');
                } else {
                    appendToConsole(`⚠️ Package failed, continuing...`, 'stderr');
                }
            }
            
        } catch (error) {
            appendToConsole(`❌ Error: ${error.message}`, 'stderr');
            appendToConsole('Continuing to next session in 10 seconds...', 'stdout');
            
            // Wait before retrying
            await new Promise(resolve => setTimeout(resolve, 10000));
        }
        
        if (!state.continuousMode) break;
        
        // Brief pause between sessions
        appendToConsole('\n⏳ Starting next session in 5 seconds...', 'stdout');
        await new Promise(resolve => setTimeout(resolve, 5000));
    }
    
    appendToConsole('\n🛑 24/7 Mode stopped.', 'stdout');
    appendToConsole(`   Total sessions completed: ${state.continuousCount}`, 'stdout');
}

elements.continuousBtn?.addEventListener('click', async () => {
    if (state.isGenerating || state.continuousMode) return;
    
    state.continuousMode = true;
    state.continuousCount = 0;
    state.isGenerating = true;
    
    // Update UI
    elements.generateBtn.disabled = true;
    elements.continuousBtn.classList.add('hidden');
    elements.stopContinuousBtn.classList.remove('hidden');
    
    elements.progressSection.classList.remove('hidden');
    elements.resultsSection.classList.add('hidden');
    elements.console.innerHTML = '';
    elements.progressFill.classList.add('indeterminate');
    
    appendToConsole('🔄 24/7 Continuous Mode ACTIVATED', 'stdout');
    appendToConsole('   Will generate random apps and run them continuously', 'stdout');
    appendToConsole('   Press "Stop 24/7" to end\n', 'stdout');
    
    await runContinuousMode();
    
    // Reset UI
    state.isGenerating = false;
    state.continuousMode = false;
    elements.generateBtn.disabled = false;
    elements.continuousBtn.classList.remove('hidden');
    elements.stopContinuousBtn.classList.add('hidden');
    elements.progressFill.classList.remove('indeterminate');
});

elements.stopContinuousBtn?.addEventListener('click', () => {
    state.continuousMode = false;
    appendToConsole('\n⏹️ Stopping 24/7 mode after current session...', 'stdout');
});

console.log('Synth Endpoint Studio loaded');
