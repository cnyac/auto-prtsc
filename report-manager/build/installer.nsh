; 自定义安装目录逻辑
; 默认安装到用户主目录下的 "报告管理工具" 文件夹
; 用户在安装界面可自由选择其他盘符，文件夹名始终保留
!macro customInstall
  ; 已由 NSIS 配置处理
!macroend

!macro customInit
  ; 若用户未指定路径，默认安装到 $PROFILE\报告管理工具
  ; 用户可在界面中改为 D:\报告管理工具 等任意位置
  ${If} $InstDir == ""
    StrCpy $InstDir "$PROFILE\报告管理工具"
  ${EndIf}
!macroend
