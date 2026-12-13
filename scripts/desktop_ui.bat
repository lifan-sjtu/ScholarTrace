@echo off
rem 启动 ScholarTrace 桌面窗口（原生窗口，不是浏览器）
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
if "%PYTHON%"=="" set "PYTHON=D:\software\anaconda3\envs\py311\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] 找不到 Python：%PYTHON%
  exit /b 1
)
"%PYTHON%" scripts\desktop_ui.py %~1
