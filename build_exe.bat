@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [Error] .venv not found. Please run start.bat once first.
    pause
    exit /b 1
)

for /f "tokens=2 delims==" %%A in ('findstr /r "^APP_VERSION *= *" src\ui\app.py') do set "RAW_VER=%%A"
if defined RAW_VER (
    set "APP_VERSION=!RAW_VER: =!"
    set "APP_VERSION=!APP_VERSION:"=!"
)
if not defined APP_VERSION (
    echo [Error] Could not read APP_VERSION from src\ui\app.py
    pause
    exit /b 1
)
set "EXE_NAME=Nexora_!APP_VERSION!"

if exist "dist\!EXE_NAME!.exe" (
    if not exist "releases\backup" mkdir "releases\backup"
    for /f "delims=" %%I in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "BACKUP_TS=%%I"
    copy /Y "dist\!EXE_NAME!.exe" "releases\backup\!EXE_NAME!_!BACKUP_TS!.exe" >nul
    echo [Backup] Saved previous build to releases\backup\!EXE_NAME!_!BACKUP_TS!.exe
)

".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin --name "!EXE_NAME!" --icon "assets\nexora.ico" --workpath "%TEMP%\nexora_build" --distpath "%TEMP%\nexora_dist" --add-binary "vendor\7zr.exe;vendor" --add-data "assets\nexora.ico;assets" --add-data "assets\nexora.png;assets" --add-data "assets\flexoki_theme.json;assets" --add-data "assets\icons\png;assets\icons\png" --add-data "assets\icons\games_png;assets\icons\games_png" --add-data "assets\icons\games_app;assets\icons\games_app" --collect-all customtkinter --collect-all py7zr "main.py"
if errorlevel 1 (
    echo [Error] PyInstaller build failed.
    pause
    exit /b 1
)

if not exist "dist" mkdir "dist"
copy /Y "%TEMP%\nexora_dist\!EXE_NAME!.exe" "dist\!EXE_NAME!.exe" >nul
if exist "releases\change_!APP_VERSION!.md" (
    copy /Y "releases\change_!APP_VERSION!.md" "dist\" >nul
    echo [Notes] Copied releases\change_!APP_VERSION!.md to dist
) else (
    echo [Warn] No release notes found: releases\change_!APP_VERSION!.md
)
echo [Done] Built dist\!EXE_NAME!.exe successfully!
pause
