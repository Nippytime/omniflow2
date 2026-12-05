@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-windows\Scripts\python.exe" (
    py -3.13 -m venv .venv-windows
    if errorlevel 1 py -3.12 -m venv .venv-windows
)
if not exist ".venv-windows\Scripts\python.exe" (
    echo Install 64-bit Python 3.13 or 3.12 from https://www.python.org/downloads/
    pause
    exit /b 1
)
".venv-windows\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv-windows\Scripts\python.exe" -m pip install -r requirements-desktop.txt
if errorlevel 1 goto failed
".venv-windows\Scripts\python.exe" -c "import win32api, win32gui, win32process, psutil, cv2, numpy; from PIL import ImageGrab; from PySide6.QtWidgets import QApplication; from rapidocr import RapidOCR; import onnxruntime; print('Native dependencies available')"
if errorlevel 1 goto failed
echo Setup complete. Open start-windows.bat.
pause
exit /b 0
:failed
echo Installation or dependency check failed.
pause
exit /b 1
