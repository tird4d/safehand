@echo off
rem Start Mini-KIS, the test KIS. Double-click it, or run with options:
rem   run_kis.bat --chaos high --seed 42
rem   run_kis.bat --chaos off --data %TEMP%\letters.json
rem Without options: --chaos low (random popups and slow saves, as in the demo).

cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Python venv not found. Setup: see README.md
    pause
    exit /b 1
)
set PYTHONIOENCODING=utf-8
if "%~1"=="" (
    ".venv\Scripts\python.exe" -m mini_kis.app --chaos low
) else (
    ".venv\Scripts\python.exe" -m mini_kis.app %*
)
if errorlevel 1 pause
