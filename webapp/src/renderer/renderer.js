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
    isGenerating: false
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
    extendSection: document.getElementById('extend-section'),
    
    // Presets
    businessChips: document.querySelectorAll('#business-presets .chip'),
    styleChips: document.querySelectorAll('#style-presets .chip'),
    workflowChips: document.querySelectorAll('#workflow-presets .chip'),
    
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
    
    // Actions
    generateBtn: document.getElementById('generate-btn'),
    progressSection: document.getElementById('progress-section'),
    progressFill: document.querySelector('.progress-fill'),
    console: document.getElementById('console'),
    
    // Status
    status: document.getElementById('status'),
    statusText: document.querySelector('.status-text')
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
        elements.extendSection.classList.toggle('hidden', mode !== 'video-extend');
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
    elements.selectedVideo.querySelector('.file-name').textContent = path.split('/').pop();
}

elements.selectedVideo.querySelector('.file-remove').addEventListener('click', () => {
    state.videoPath = null;
    elements.videoDrop.classList.remove('hidden');
    elements.selectedVideo.classList.add('hidden');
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
    
    // Show progress
    elements.progressSection.classList.remove('hidden');
    elements.console.innerHTML = '';
    elements.progressFill.classList.add('indeterminate');
    
    try {
        const options = {
            mode: state.mode,
            prompt: elements.customPrompt.value,
            appName: elements.appName.value,
            iterations: parseInt(elements.iterations.value),
            llmStructure: elements.llmStructure.checked,
            videoPath: state.videoPath,
            duration: parseFloat(elements.duration.value),
            variation: parseInt(elements.variation.value) / 100,
            provider: elements.provider.value,
            geminiKey: elements.geminiKey.value,
            generateApp: elements.generateApp.checked
        };
        
        appendToConsole('Starting generation...', 'stdout');
        appendToConsole(`Mode: ${options.mode}`, 'stdout');
        appendToConsole(`Provider: ${options.provider}`, 'stdout');
        
        const result = await window.synth.generateSession(options);
        
        appendToConsole('\n✅ Generation complete!', 'stdout');
        appendToConsole(`Output: ${result.outputPath}`, 'stdout');
        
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

console.log('Synth Endpoint Studio loaded');
