@echo off
rem Start Mini-KIS, the test KIS. Double-click it, or run with options:
rem   run_kis.bat --chaos high --seed 42
rem   run_kis.bat --chaos off --data %TEMP%\letters.json
rem Without options: --chaos low (random popups and slow saves, as in the demo).
rem pythonw = Python without a console, and "start" does not wait for it:
rem this window closes at once and only the Mini-KIS window stays.

cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Python venv not found. Setup: see README.md
    pause
    exit /b 1
)
if "%~1"=="" (
    start "" ".venv\Scripts\pythonw.exe" -m mini_kis.app --chaos low
) else (
    start "" ".venv\Scripts\pythonw.exe" -m mini_kis.app %*
)
