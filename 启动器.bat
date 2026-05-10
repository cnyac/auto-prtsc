@echo off
chcp 65001 >nul
cd /d "%~dp0"

set PYTHON=

REM 1) 便携 Python
if exist "python\python.exe" set PYTHON=python\python.exe

REM 2) 常见 Anaconda 环境
if "%PYTHON%"=="" if exist "D:\Anaconda\envs\py310\python.exe" set PYTHON=D:\Anaconda\envs\py310\python.exe

if "%PYTHON%"=="" (
    where py >nul 2>&1
    if not errorlevel 1 set PYTHON=py
)

if "%PYTHON%"=="" (
    where python >nul 2>&1
    if not errorlevel 1 for /f "delims=" %%i in ('where python') do set PYTHON=%%i
)

if "%PYTHON%"=="" (
    echo [错误] 未找到 Python。请安装 Python 3.10+ 或确认压缩包已完整解压。
    pause
    exit /b 1
)

echo Python: %PYTHON%
echo.
echo 正在启动...
echo   [窗口1] 形态复盘引擎  http://127.0.0.1:5002
echo   [窗口2] 定时调度器   (ETF监控 / 每日更新)
echo.

start "形态复盘引擎" cmd /k ""%PYTHON%" launcher.py"
start "定时调度器" cmd /k ""%PYTHON%" scheduler.py"
