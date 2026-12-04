@echo off
rem 双击启动圆桌：优先用 app\圆桌.exe（独立窗口，关窗口即退出）；还没编译时退回 pythonw。
rem 想看运行日志、用 Ctrl+C 退出，请改用 start_console.bat。
cd /d "%~dp0"
if exist "%~dp0app\圆桌.exe" (
  start "" "%~dp0app\圆桌.exe"
  exit /b
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%~dp0server.py" --app
) else (
  start "" python "%~dp0server.py" --app
)
