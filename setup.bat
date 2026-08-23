@echo off
title AI Thumbnail Studio - Quick Setup
echo =====================================================================
echo                AI THUMBNAIL STUDIO - SETUP WIZARD
echo =====================================================================
echo.

python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] Python is not installed or not in PATH.
    echo     Please install Python 3.10+ from python.org and check "Add to PATH".
    pause
    exit /b 1
)

echo [*] Launching Setup Wizard...
echo.
python setup_wizard.py

pause
