@echo off
rem 启动交互式看板并打开浏览器：scripts\serve_ui.bat [port]
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
if "%PYTHON%"=="" set "PYTHON=D:\software\anaconda3\envs\py311\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] 找不到 Python：%PYTHON%
  exit /b 1
)
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8787"
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 2; Start-Process 'http://127.0.0.1:%PORT%/'"
"%PYTHON%" -m scholartrace.cli serve --port %PORT%
