@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m omniflow.desktop_ui
) else (
    python -m omniflow.desktop_ui
)
if errorlevel 1 pause
