; ============================================================================
; 自定义安装逻辑
; - 默认安装到 $PROFILE\Sonetto，用户可改盘符
; - Sonetto 同 appId 升级：electron-builder NSIS 模板自动检测并静默卸载
;   旧版 Sonetto，把 $InstDir 预填为旧版路径
; - v1.x「报告管理工具」（appId=com.patternreplay.reportmanager）升级：
;   本脚本手动查老 appId 的卸载注册表项，静默卸载老安装，并保留 %APPDATA%
;   下的老数据目录供 main.js 启动时迁移；迁移完成后 main.js 删除老 %APPDATA%
; - userData 位于 %APPDATA%\Sonetto\，deleteAppDataOnUninstall=false，
;   跨版本升级时栏目和报告数据保留
; ============================================================================

!macro customInit
  ; 默认安装目录
  ${If} $InstDir == ""
    StrCpy $InstDir "$PROFILE\Sonetto"
  ${EndIf}

  ; ── 同 appId（Sonetto）升级检测 ────────────────────────────────────────
  ReadRegStr $0 HKCU "${INSTALL_REGISTRY_KEY}" "InstallLocation"
  ${If} $0 != ""
    ReadRegStr $1 HKCU "${INSTALL_REGISTRY_KEY}" "DisplayVersion"
    MessageBox MB_OKCANCEL|MB_ICONINFORMATION \
      "检测到已安装的 Sonetto v$1$\r$\n位置：$0$\r$\n$\r$\n点击 [确定] 升级到 v${VERSION}（栏目和报告数据自动保留）$\r$\n点击 [取消] 退出安装" \
      IDOK upgradeOK IDCANCEL upgradeCancel
    upgradeCancel:
      Abort
    upgradeOK:
      StrCpy $InstDir "$0"
  ${EndIf}

  ; ── v1.x 老版本「报告管理工具」检测 + 静默卸载 ────────────────────────
  ; electron-builder NSIS 把 uninstall key 命名为 GUID（从 appId 哈希），不是
  ; appId 字符串，所以无法硬编码 key。改为枚举 Uninstall\* 子键，按 DisplayName
  ; == "报告管理工具" 匹配。
  StrCpy $4 0
  StrCpy $2 ""
  StrCpy $3 ""
  StrCpy $5 ""
  legacyEnumLoop:
    EnumRegKey $6 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall" $4
    StrCmp $6 "" legacyEnumDone
    ReadRegStr $7 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\$6" "DisplayName"
    ${If} $7 == "报告管理工具"
      ReadRegStr $2 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\$6" "UninstallString"
      ReadRegStr $3 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\$6" "InstallLocation"
      StrCpy $5 $6
      Goto legacyEnumDone
    ${EndIf}
    IntOp $4 $4 + 1
    Goto legacyEnumLoop
  legacyEnumDone:

  ${If} $2 != ""
    MessageBox MB_OKCANCEL|MB_ICONINFORMATION \
      "检测到旧版「报告管理工具」$\r$\n位置：$3$\r$\n$\r$\n点击 [确定] 自动卸载旧版并升级到 Sonetto v${VERSION}$\r$\n（栏目和报告数据会自动迁移，无需手动操作）$\r$\n$\r$\n点击 [取消] 退出安装" \
      IDOK legacyOK IDCANCEL legacyCancel
    legacyCancel:
      Abort
    legacyOK:
      ; 静默运行老卸载器（_?= 让卸载器留下自身可执行文件，便于我们清理整目录）
      ExecWait '$2 /S _?=$3'
      ; 清理卸载器残余与老安装目录
      Delete "$3\Uninstall 报告管理工具.exe"
      Delete "$3\Uninstall*.exe"
      RMDir /r "$3"
      ; 清理桌面与开始菜单的老快捷方式（旧 shortcutName=报告管理工具）
      Delete "$DESKTOP\报告管理工具.lnk"
      Delete "$SMPROGRAMS\报告管理工具\报告管理工具.lnk"
      RMDir "$SMPROGRAMS\报告管理工具"
      ; 老注册表残余兜底删除（卸载器一般已删，这里防御性清理）
      DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\$5"
  ${EndIf}
!macroend

!macro customInstall
  ; 写入升级所需的注册信息由 electron-builder 自动处理
  ; v1.5.0+：Python 后端 + 数据分离架构
  ;   - Python embed + 代码 → $INSTDIR\resources\python-backend\
  ;     （随软件版本更新；卸载/升级时整目录由 electron-builder 默认清理）
  ;   - 数据快照 → %APPDATA%\Sonetto\data\
  ;     （客户解压数据包到这里；卸载默认不删 userData → 数据保留）
  ;   - 凭证 .env → %APPDATA%\Sonetto\.env
  ;     （onboarding 写入；同样卸载默认保留）
!macroend

!macro customUnInit
  ; 卸载时不删除 userData（除非用户从控制面板执行卸载并选择清理）
  ; deleteAppDataOnUninstall = false（默认），保留 %APPDATA%\Sonetto 目录
  ; 这意味着：data/ 数据快照 + .env 凭证 + report_catalog.json 报告库
  ; 跨版本升级 / 卸载重装 都自动保留
!macroend

!macro customUnInstall
  ; 卸载时显式不动 %APPDATA%\Sonetto\data\（防御性 — 默认行为也是不删）
  ; 如未来需要"完全清理"选项再扩展
!macroend
