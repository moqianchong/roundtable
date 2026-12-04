@echo off
rem 在终端窗口里运行圆桌（能看到日志，Ctrl+C 退出；关网页不会自动退出）。
chcp 65001 >nul
cd /d "%~dp0"
python server.py
pause
