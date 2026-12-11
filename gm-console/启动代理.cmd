@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"

rem ============================================================
rem  GM 控制台 本地代理：后台启动（不弹窗口）
rem  重复双击不会起第二个进程（proxy.py 自己检测已在跑的实例后直接退出）
rem  停止：双击同目录的「停止代理.vbs」
rem ============================================================

set "PY="
if exist "C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe" set "PY=C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if not defined PY if exist "C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe" set "PY=C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe"
if not defined PY if exist "C:\Python311\python.exe" set "PY=C:\Python311\python.exe"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo [错误] 没找到 python.exe。请安装 Python 3，或用「启动代理_带窗口.bat」看报错。
  pause
  exit /b 1
)
if not exist "%~dp0proxy.py" (
  echo [错误] 找不到 proxy.py，请把本文件放在 gm-console 目录下。
  pause
  exit /b 1
)

echo 正在启动代理 http://127.0.0.1:8899/ ...
rem 日志重定向到 proxy.log；/b 表示不新开窗口
rem 优先用 pythonw.exe：无控制台，日志由 proxy.py 自己写 proxy.log
set "PYW=%PY%"
for %%I in ("%PY%") do if exist "%%~dpIpythonw.exe" set "PYW=%%~dpIpythonw.exe"
start "" /b "%PYW%" "%~dp0proxy.py" --port 8899
rem 等 2 秒（不能用 timeout：PATH 里若有 GNU timeout 会抢同名命令）
ping -n 3 127.0.0.1 >nul
start "" "http://127.0.0.1:8899/"
exit /b 0
