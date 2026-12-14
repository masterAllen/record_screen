@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
    echo 未找到 pythonw.exe，无法启动托盘。
    pause
    exit /b 1
)
start "" pythonw "%~dp0tray_app.py"
