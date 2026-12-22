const { contextBridge, ipcRenderer, webUtils } = require('electron');

const listeners = new Set();
ipcRenderer.on('pc:event', (_event, message) => {
  for (const listener of listeners) listener(message);
});

contextBridge.exposeInMainWorld('papercraft', {
  platform: process.platform,
  call: (method, params) => ipcRenderer.invoke('pc:call', method, params),
  onEvent(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  readPdf: (path) => ipcRenderer.invoke('pc:readPdf', path),
  chooseFolder: (current, title) => ipcRenderer.invoke('pc:chooseFolder', current, title),
  choosePdfs: (options) => ipcRenderer.invoke('pc:choosePdfs', options),
  saveFile: (options) => ipcRenderer.invoke('pc:saveFile', options),
  openExternal: (url) => ipcRenderer.invoke('pc:openExternal', url),
  showItem: (path) => ipcRenderer.invoke('pc:showItem', path),
  setTheme: (colors) => ipcRenderer.invoke('pc:theme', colors),
  startFolder: () => ipcRenderer.invoke('pc:startFolder'),
  pathForFile: (file) => webUtils.getPathForFile(file),
  printPdf: (options) => ipcRenderer.invoke('pc:printPdf', options),
  update: (action, version) => ipcRenderer.invoke('pc:update', action, version),
  appInfo: () => ipcRenderer.invoke('pc:appInfo'),
  relaunch: (options) => ipcRenderer.invoke('pc:relaunch', options),
  onFlush(flush) {
    ipcRenderer.on('pc:flush', async () => {
      await flush();
      ipcRenderer.send('pc:flushed');
    });
  },
});
