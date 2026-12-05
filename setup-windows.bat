@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "VENV=.venv-windows"
set "PYTHON=%VENV%\Scripts\python.exe"

rem A python.exe or pip --version alone does not prove pip's install command works.
if not exist "%VENV%" goto create
call :probe
if not errorlevel 1 goto install

echo Existing Windows environment is unusable. Checking for a replacement Python...
call :select_python
if errorlevel 1 goto no_python
set "BACKUP=%VENV%-broken-%RANDOM%-%RANDOM%"
echo Preserving the damaged environment as %BACKUP%.
ren "%VENV%" "%BACKUP%"
if errorlevel 1 goto failed
goto build

:create
call :select_python
if errorlevel 1 goto no_python

:build
py %PYVER% -I -m venv "%VENV%"
if errorlevel 1 goto failed
call :probe
if not errorlevel 1 goto install
echo Bootstrapping bundled pip...
"%PYTHON%" -I -m ensurepip --upgrade
if errorlevel 1 goto failed
call :probe
if errorlevel 1 goto failed

:install
rem Use the working bundled pip. Do not unconditionally replace pip itself.
"%PYTHON%" -I -m pip install --no-cache-dir -r requirements-desktop.txt
if errorlevel 1 goto failed
"%PYTHON%" -I -m pip check
if errorlevel 1 goto failed
"%PYTHON%" -I -c "import win32api, win32gui, win32process, psutil, cv2, numpy; from PIL import ImageGrab; from PySide6.QtWidgets import QApplication; from rapidocr import RapidOCR; import onnxruntime; print('Native dependencies available')"
if errorlevel 1 goto failed
echo Setup complete. Open start-windows.bat.
pause
exit /b 0

:probe
if not exist "%VENV%\pyvenv.cfg" exit /b 1
if not exist "%PYTHON%" exit /b 1
"%PYTHON%" -I -c "import sys, struct; assert sys.prefix != sys.base_prefix and sys.version_info[:2] in ((3, 12), (3, 13)) and struct.calcsize('P') == 8" >nul 2>&1
if errorlevel 1 exit /b 1
"%PYTHON%" -I -m pip install --help >nul 2>&1
exit /b %errorlevel%

:select_python
py -3.13 -I -c "import struct, ensurepip; assert struct.calcsize('P') == 8" >nul 2>&1
if not errorlevel 1 (
    set "PYVER=-3.13"
    exit /b 0
)
py -3.12 -I -c "import struct, ensurepip; assert struct.calcsize('P') == 8" >nul 2>&1
if not errorlevel 1 (
    set "PYVER=-3.12"
    exit /b 0
)
exit /b 1

:no_python
echo Install 64-bit Python 3.13 or 3.12 with the Python launcher and pip from https://www.python.org/downloads/
pause
exit /b 1

:failed
echo Installation or dependency check failed.
echo Review the error above. Close any running OmniFlow2 instances and retry.
echo Saved workflows in LocalAppData are not changed by this installer.
pause
exit /b 1
