@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ========================================
echo  形态复盘引擎 启动器
echo ========================================
echo.
echo 正在启动两个独立进程...
echo   窗口1: 形态复盘引擎  (http://127.0.0.1:5002)
echo   窗口2: 定时调度器    (ETF监控 / 每日更新)
echo.

start "形态复盘引擎" cmd /k "cd /d "%~dp0" && python launcher.py"
start "定时调度器"   cmd /k "cd /d "%~dp0" && python scheduler.py"

echo 两个窗口已启动，本窗口可关闭。
timeout /t 5
