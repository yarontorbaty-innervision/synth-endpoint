const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('synth', {
    selectVideo: () => ipcRenderer.invoke('select-video'),
    selectOutputDir: () => ipcRenderer.invoke('select-output-dir'),
    generateSession: (options) => ipcRenderer.invoke('generate-session', options),
    checkDependencies: () => ipcRenderer.invoke('check-dependencies'),
    onProgress: (callback) => {
        ipcRenderer.on('generation-progress', (event, data) => callback(data));
    }
});
