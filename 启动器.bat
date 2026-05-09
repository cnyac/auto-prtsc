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

echo 正在启动形态复盘引擎 (端口 5002)...
echo Python: %PYTHON%
echo.
echo 浏览器将自动打开 http://127.0.0.1:5002
echo 按 Ctrl+C 可停止服务
echo ========================================
echo.

"%PYTHON%" launcher.py
if %ERRORLEVEL% neq 0 (
    echo.
    echo [错误] 启动失败 (错误码 %ERRORLEVEL%)，请检查上方报错信息。
    pause
) else (
    echo.
    echo [提示] 服务已停止
    pause
)
