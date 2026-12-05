@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-windows\Scripts\python.exe" (
    echo Run setup-windows.bat first.
    pause
    exit /b 1
)
".venv-windows\Scripts\python.exe" -m omniflow.desktop_ui
if errorlevel 1 pause
