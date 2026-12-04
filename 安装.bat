@echo off
rem 双击运行：打开图形安装界面（中文 / English），不用看命令行。这台电脑上没装的编程智能体会直接跳过。
rem 想在命令行里装（比如让 AI 代装）：运行 安装.bat /console，或直接运行 install.ps1 -Yes。
cd /d "%~dp0"
if /i "%~1"=="/console" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Yes
  pause
  exit /b
)
start "" powershell -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0setup_gui.ps1" -Mode install
