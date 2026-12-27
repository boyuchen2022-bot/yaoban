@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" tools\run.py --public
) else (
    python tools\run.py --public
)
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0
