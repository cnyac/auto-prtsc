@echo off
chcp 65001 >nul

set "DIR=%~dp0"

echo 正在启动形态复盘引擎和定时调度器...

powershell -NoProfile -Command "Start-Process cmd -ArgumentList '/k python launcher.py' -WorkingDirectory '%DIR%'"
powershell -NoProfile -Command "Start-Process cmd -ArgumentList '/k python scheduler.py' -WorkingDirectory '%DIR%'"

echo 已启动，本窗口 3 秒后自动关闭。
timeout /t 3 /nobreak >nul
