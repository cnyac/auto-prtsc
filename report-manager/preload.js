const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  catalog: {
    read:  ()       => ipcRenderer.invoke('catalog:read'),
    write: (data)   => ipcRenderer.invoke('catalog:write', data),
  },
  dialog: {
    openFolder: ()                        => ipcRenderer.invoke('dialog:openFolder'),
    openFiles:  ()                        => ipcRenderer.invoke('dialog:openFiles'),
    saveFile:   (defaultName, content)    => ipcRenderer.invoke('dialog:saveFile', defaultName, content),
  },
  fs: {
    scanFolder: (folderPath)              => ipcRenderer.invoke('fs:scanFolder', folderPath),
    readFile:   (filePath)                => ipcRenderer.invoke('fs:readFile', filePath),
    writeFile:  (filePath, content)       => ipcRenderer.invoke('fs:writeFile', filePath, content),
    getMtime:   (filePath)                => ipcRenderer.invoke('fs:getMtime', filePath),
    exists:     (filePath)                => ipcRenderer.invoke('fs:exists', filePath),
    deleteFile: (filePath)                => ipcRenderer.invoke('fs:deleteFile', filePath),
  },
  menu: {
    on: (channel, callback) => {
      const allowed = ['menu:importFiles', 'menu:importFromFolders'];
      if (allowed.includes(channel)) {
        ipcRenderer.on(channel, () => callback());
      }
    },
  },
});
