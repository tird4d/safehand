@echo off
rem Start the agent control panel (Start/Stop, settings, live log).
rem Needs the gateway (WSL) and Mini-KIS (run_kis.bat) running; enter the agent token in the panel.
rem pythonw = Python without a console, and "start" does not wait for it:
rem this window closes at once and only the panel stays.

cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Python venv not found. Setup: see README.md
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m agent.ui
