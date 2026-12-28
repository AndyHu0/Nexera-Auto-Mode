@echo off
cd /d "%~dp0"

rem 依 requirements.txt 的 SHA-256 判斷是否需要重新安裝依賴：內容變更（或尚未安裝）時才執行 pip。
set "REQ_HASH="
for /f "delims=" %%H in ('powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 -LiteralPath requirements.txt).Hash"') do set "REQ_HASH=%%H"
if not defined REQ_HASH (
    echo [Error] Failed to compute the SHA-256 of requirements.txt.
    pause
    exit /b 1
)
set "REQ_STAMP=.venv\requirements.sha256"
set "INSTALLED_HASH="
if exist "%REQ_STAMP%" set /p INSTALLED_HASH=<"%REQ_STAMP%"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [Info] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 goto :venv_failed
)

if "%INSTALLED_HASH%"=="%REQ_HASH%" goto :launch

echo [Info] Installing dependencies from requirements.txt...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :pip_failed
>"%REQ_STAMP%" echo %REQ_HASH%
goto :launch

:venv_failed
echo [Error] Failed to create virtual environment. Please install Python 3.11+.
pause
exit /b 1

:pip_failed
echo [Error] Failed to install dependencies. Please check network connection.
pause
exit /b 1

:launch
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = (Get-Location).Path; Start-Process -FilePath (Join-Path $d '.venv\Scripts\pythonw.exe') -ArgumentList ('\"' + (Join-Path $d 'main.py') + '\"') -WorkingDirectory $d -Verb RunAs"
