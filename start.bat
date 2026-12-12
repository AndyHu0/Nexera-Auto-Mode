@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [Info] Creating virtual environment and installing dependencies...
    python -m venv .venv
    if errorlevel 1 (
        echo [Error] Failed to create virtual environment. Please install Python 3.11+.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [Error] Failed to install dependencies. Please check network connection.
        pause
        exit /b 1
    )
)

start "" ".venv\Scripts\pythonw.exe" "main.py"
