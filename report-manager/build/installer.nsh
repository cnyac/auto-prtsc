; ============================================================================
; 自定义安装逻辑
; - 默认安装到 $PROFILE\Sonetto，用户可改盘符
; - 升级安装：electron-builder NSIS 模板会自动通过 appId 检测旧版本，
;   把 $InstDir 预填为旧版安装路径，并在安装前静默卸载（保留 userData）
; - userData 位于 %APPDATA%\Sonetto\report_catalog.json，
;   `deleteAppDataOnUninstall` 默认 false，跨版本升级时栏目和报告数据保留
; - 从 v1.x「报告管理工具」升级而来的老用户，main.js 启动时会自动迁移
;   %APPDATA%\报告管理工具\ → %APPDATA%\Sonetto\
; ============================================================================

!macro customInit
  ; 若 electron-builder 未自动从注册表读取出旧路径，则默认到用户主目录
  ${If} $InstDir == ""
    StrCpy $InstDir "$PROFILE\Sonetto"
  ${EndIf}

  ; 检测旧版本：读取 electron-builder 写入的 uninstall 注册表键
  ; INSTALL_REGISTRY_KEY 由 electron-builder 在编译期注入
  ReadRegStr $0 HKCU "${INSTALL_REGISTRY_KEY}" "InstallLocation"
  ${If} $0 != ""
    ReadRegStr $1 HKCU "${INSTALL_REGISTRY_KEY}" "DisplayVersion"
    MessageBox MB_OKCANCEL|MB_ICONINFORMATION \
      "检测到已安装的旧版本 v$1$\r$\n位置：$0$\r$\n$\r$\n点击 [确定] 升级到 v${VERSION}（栏目和报告数据自动保留）$\r$\n点击 [取消] 退出安装" \
      IDOK upgradeOK IDCANCEL upgradeCancel
    upgradeCancel:
      Abort
    upgradeOK:
      StrCpy $InstDir "$0"
  ${EndIf}
!macroend

!macro customInstall
  ; 写入升级所需的注册信息由 electron-builder 自动处理
!macroend

!macro customUnInit
  ; 卸载时不删除 userData（除非用户从控制面板执行卸载并选择清理）
  ; deleteAppDataOnUninstall = false（默认），保留 %APPDATA%\Sonetto 目录
!macroend
