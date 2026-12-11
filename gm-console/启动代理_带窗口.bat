@echo off
title GM 控制台 - 本地代理（带窗口，关闭此窗口即停止）
cd /d "%~dp0"

echo ============================================
echo   GM 控制台 本地代理
echo   窗口保持打开 = 代理在运行；点右上角 X 关闭即停止
echo ============================================
echo.

set "PYW="
if exist "C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe" set "PYW=C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not defined PYW if exist "C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe" set "PYW=C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe"
if not defined PYW if exist "C:\Python311\python.exe" set "PYW=C:\Python311\python.exe"
if not defined PYW (
  where python >nul 2>&1 && set "PYW=python"
)
if not defined PYW (
  echo [错误] 没找到 Python，请安装 Python 3。
  pause
  exit /b 1
)

echo 使用解释器: %PYW%
echo 正在启动代理 http:\127.0.0.1:8899/ ...
echo.
"%PYW%" "%~dp0proxy.py" --port 8899
pause
