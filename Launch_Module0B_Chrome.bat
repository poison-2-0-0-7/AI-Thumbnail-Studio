@echo off
title Module 0B Prospecting Browser Launcher
cd /d "D:\Afsar\app development\AI Thumbnail Studio"
echo ============================================================
echo Launching Module 0B Human YouTube Prospecting Browser...
echo ============================================================
python -c "from modules.module_0.prospect_0b.browser_session import launch_module0b_prospecting_session; launch_module0b_prospecting_session()"
pause
