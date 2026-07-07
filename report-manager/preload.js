const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  catalog: {
    read:   ()       => ipcRenderer.invoke('catalog:read'),
    write:  (data)   => ipcRenderer.invoke('catalog:write', data),
    backup: ()       => ipcRenderer.invoke('catalog:backup'),
  },
  dialog: {
    openFolder:    ()                        => ipcRenderer.invoke('dialog:openFolder'),
    openFiles:     ()                        => ipcRenderer.invoke('dialog:openFiles'),
    saveFile:      (defaultName, content)    => ipcRenderer.invoke('dialog:saveFile', defaultName, content),
    savePackage:   (defaultName)             => ipcRenderer.invoke('dialog:savePackage', defaultName),
    openPackage:   ()                        => ipcRenderer.invoke('dialog:openPackage'),
  },
  pkg: {
    export:      (targetPath, manifest)      => ipcRenderer.invoke('pkg:export', targetPath, manifest),
    import:      (sourcePath)                => ipcRenderer.invoke('pkg:import', sourcePath),
    applyReport: (tmpDir, oldId, newId)      => ipcRenderer.invoke('pkg:applyReport', tmpDir, oldId, newId),
    cleanup:     (tmpDir)                    => ipcRenderer.invoke('pkg:cleanup', tmpDir),
    onExportProgress: (callback) => {
      ipcRenderer.removeAllListeners('pkg:exportProgress');
      ipcRenderer.on('pkg:exportProgress', (_e, data) => callback(data));
    },
  },
  fs: {
    scanFolder:     (folderPath)            => ipcRenderer.invoke('fs:scanFolder', folderPath),
    readFile:       (filePath)              => ipcRenderer.invoke('fs:readFile', filePath),
    writeFile:      (filePath, content)     => ipcRenderer.invoke('fs:writeFile', filePath, content),
    getMtime:       (filePath)              => ipcRenderer.invoke('fs:getMtime', filePath),
    exists:         (filePath)              => ipcRenderer.invoke('fs:exists', filePath),
    deleteFile:     (filePath)              => ipcRenderer.invoke('fs:deleteFile', filePath),
    copyToManaged:  (srcPath, reportId)     => ipcRenderer.invoke('fs:copyToManaged', srcPath, reportId),
    deleteManaged:  (reportId)              => ipcRenderer.invoke('fs:deleteManaged', reportId),
    reportsDir:     ()                      => ipcRenderer.invoke('fs:reportsDir'),
    openReportsDir: ()                      => ipcRenderer.invoke('fs:openReportsDir'),
  },
  menu: {
    on: (channel, callback) => {
      const allowed = ['menu:importFiles', 'menu:importFromFolders', 'menu:exportPackage', 'menu:importPackage'];
      if (allowed.includes(channel)) {
        ipcRenderer.on(channel, () => callback());
      }
    },
  },
  // 报告来源目录配置
  config: {
    getReportSourceDir:    () => ipcRenderer.invoke('config:getReportSourceDir'),
    chooseReportSourceDir: () => ipcRenderer.invoke('config:chooseReportSourceDir'),
  },
});
