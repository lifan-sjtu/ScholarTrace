@echo off
rem ============================================================
rem ScholarTrace 一键运行脚本（Windows）
rem
rem 用法：
rem   scripts\run_agent.bat                    默认 llm 策略，自动 run_id
rem   scripts\run_agent.bat rule               离线规则基线
rem   scripts\run_agent.bat llm formal-4       指定 run_id
rem   scripts\run_agent.bat llm formal-4 formal-3   从 formal-3 的状态续跑
rem
rem 可选环境变量：
rem   PYTHON   解释器路径（默认 py311 conda 环境）
rem   DRY=1    只打印阶段可用工具，不调用模型、不抓数据
rem ============================================================
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0.."

if "%PYTHON%"=="" set "PYTHON=D:\software\anaconda3\envs\py311\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] 找不到 Python：%PYTHON%
  echo         请设置环境变量 PYTHON 指向 Python 3.11 解释器。
  exit /b 1
)

set "POLICY=%~1"
if "%POLICY%"=="" set "POLICY=llm"
if /i not "%POLICY%"=="llm" if /i not "%POLICY%"=="rule" (
  echo [ERROR] policy 只能是 llm 或 rule，收到：%POLICY%
  exit /b 1
)

set "RUN_ID=%~2"
if "%RUN_ID%"=="" (
  for /f %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "RUN_ID=run-%%I"
)
set "FROM_RUN=%~3"

if not exist "outputs\logs" mkdir "outputs\logs"
set "LOG=outputs\logs\%RUN_ID%.log"

set "ARGS=--config configs\wang_rui.yaml --policy %POLICY% --run-id %RUN_ID%"
if not "%FROM_RUN%"=="" set "ARGS=%ARGS% --from-run %FROM_RUN%"
if "%DRY%"=="1" set "ARGS=%ARGS% --dry-run"

echo ============================================================
echo  ScholarTrace Agent
echo  Python : %PYTHON%
echo  Policy : %POLICY%   Run ID : %RUN_ID%
if not "%FROM_RUN%"=="" echo  From   : %FROM_RUN%
echo  Log    : %LOG%
echo ============================================================
echo.

rem PowerShell 同时输出到控制台与日志，并把 Python 的退出码带回来。
powershell -NoProfile -Command "& '%PYTHON%' -m scholartrace.cli research %ARGS% 2>&1 | Tee-Object -FilePath '%LOG%'; exit $LASTEXITCODE"
set "CODE=%ERRORLEVEL%"

echo.
echo [DONE] 退出码 %CODE%，日志：%LOG%
echo 看板：scripts\run_dashboard.bat %RUN_ID%
exit /b %CODE%
