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
  // 引擎 / 报告管理 模式切换（Sonetto 一统天下的双模式 UI）
  mode: {
    switchToReports:    () => ipcRenderer.invoke('mode:switchToReports'),
    switchToEngine:     () => ipcRenderer.invoke('mode:switchToEngine'),
    switchToOnboarding: () => ipcRenderer.invoke('mode:switchToOnboarding'),
    current:            () => ipcRenderer.invoke('mode:current'),
  },
  // 后端状态（loading 页与诊断用）
  backend: {
    logPath:   () => ipcRenderer.invoke('backend:logPath'),
    openLog:   () => ipcRenderer.invoke('backend:openLog'),
    isRunning: () => ipcRenderer.invoke('backend:isRunning'),
  },
  // loading 页接收主进程进度消息
  loading: {
    onUpdate: (callback) => {
      ipcRenderer.on('loading:msg', (_e, text) => callback('msg', text));
      ipcRenderer.on('loading:err', (_e, html) => callback('err', html));
    },
  },
  // 首启向导
  setup: {
    status:        ()        => ipcRenderer.invoke('setup:status'),
    openDataDir:   ()        => ipcRenderer.invoke('setup:openDataDir'),
    chooseDataDir: ()        => ipcRenderer.invoke('setup:chooseDataDir'),
    saveToken:     (payload) => ipcRenderer.invoke('setup:saveToken', payload),
    complete:      ()        => ipcRenderer.invoke('setup:complete'),
  },
});
