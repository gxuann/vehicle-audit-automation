@echo off
chcp 65001 >nul
setlocal EnableExtensions

cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"

echo [1/4] Checking Python environment...
if not exist "%PYTHON%" (
    py -3 -m venv .venv
    if errorlevel 1 (
        echo.
        echo Python 3 was not found. Please install Python 3.10 or newer from https://www.python.org/downloads/
        echo Remember to check "Add python.exe to PATH" during installation.
        pause
        exit /b 1
    )
)

echo [2/4] Installing dependencies...
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :error
"%PYTHON%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :error

echo [3/4] Installing Chromium for Playwright...
"%PYTHON%" -m playwright install chromium
if errorlevel 1 goto :error

echo [4/5] Building Windows application...
"%PYTHON%" -m PyInstaller --noconfirm --windowed --name "车辆审核助手" ^
  --collect-all playwright ^
  --hidden-import app_runtime ^
  --hidden-import approve_vehicles ^
  --hidden-import login_only ^
  vehicle_audit_gui.py
if errorlevel 1 goto :error

echo [5/5] Bundling Chromium and creating ZIP...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bundle_windows.ps1"
if errorlevel 1 goto :error

echo.
echo Build complete.
echo Executable: dist\车辆审核助手\车辆审核助手.exe
echo ZIP: dist\车辆审核助手-Windows.zip
echo.
pause
exit /b 0

:error
echo.
echo Build failed. Please check the error messages above.
pause
exit /b 1
