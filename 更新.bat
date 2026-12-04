@echo off
rem 双击运行：打开图形更新界面（中文 / English）。只换程序文件，聊天记录和文件不会动。
rem 把新的安装包拖到这个文件上，就直接用那个安装包更新。命令行更新：运行 update.ps1 -Zip 安装包路径。
cd /d "%~dp0"
if "%~1"=="" (
  start "" powershell -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0setup_gui.ps1" -Mode update
) else (
  start "" powershell -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0setup_gui.ps1" -Mode update -Zip "%~1" -Auto
)
