const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('synth', {
    // Platform info
    platform: process.platform,  // 'darwin', 'win32', 'linux'
    isWindows: process.platform === 'win32',
    isMac: process.platform === 'darwin',
    
    // File selection
    selectVideo: () => ipcRenderer.invoke('select-video'),
    selectOutputDir: () => ipcRenderer.invoke('select-output-dir'),
    
    // Generation
    generateSession: (options) => ipcRenderer.invoke('generate-session', options),
    onProgress: (callback) => {
        ipcRenderer.on('generation-progress', (event, data) => callback(data));
    },
    
    // Downloads
    downloadWorkflow: (workflowPath) => ipcRenderer.invoke('download-workflow', workflowPath),
    packageApp: (options) => ipcRenderer.invoke('package-app', options),
    openFolder: (folderPath) => ipcRenderer.invoke('open-folder', folderPath),
    runPackagedApp: (options) => ipcRenderer.invoke('run-packaged-app', options),
    
    // AWS
    deployToAws: (options) => ipcRenderer.invoke('deploy-to-aws', options),
    getAwsConfig: () => ipcRenderer.invoke('get-aws-config'),
    
    // Status
    checkDependencies: () => ipcRenderer.invoke('check-dependencies'),
    getRecentSessions: () => ipcRenderer.invoke('get-recent-sessions')
});
