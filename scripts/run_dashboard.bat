@echo off
rem 打开某次运行的交互式证据看板：scripts\run_dashboard.bat <run_id>
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
if "%PYTHON%"=="" set "PYTHON=D:\software\anaconda3\envs\py311\python.exe"
set "RUN_ID=%~1"
if "%RUN_ID%"=="" (
  echo 用法：scripts\run_dashboard.bat ^<run_id^>
  echo 例如：scripts\run_dashboard.bat formal-3
  exit /b 1
)
"%PYTHON%" -m scholartrace.cli dashboard --config configs\wang_rui.yaml --run-id "%RUN_ID%"
if errorlevel 1 exit /b 1
start "" "outputs\runs\%RUN_ID%\dashboard.html"
