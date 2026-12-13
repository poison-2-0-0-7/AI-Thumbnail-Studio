@echo off
setlocal EnableExtensions
title TAI Control Center Launcher

:: Resolve project root independently of caller working directory
set "TAI_ROOT=%~dp0"
if "%TAI_ROOT:~-1%"=="\" set "TAI_ROOT=%TAI_ROOT:~0,-1%"
pushd "%TAI_ROOT%" >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo ============================================================
    echo [ERROR] Could not access TAI project root: "%TAI_ROOT%"
    echo ============================================================
    echo.
    if not defined TAI_NO_PAUSE pause
    exit /b 1
)

if not exist "%TAI_ROOT%\logs" mkdir "%TAI_ROOT%\logs" >nul 2>&1
set "TAI_LOG=%TAI_ROOT%\logs\launcher.log"
if defined PYTHONPATH (
    set "PYTHONPATH=%TAI_ROOT%;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%TAI_ROOT%"
)

:: Resolve a working Python executable (prefer local venv, verify non-stub execution)
set "TAI_PY="
set "TAI_PY_ARGS="
if exist "%TAI_ROOT%\.venv\Scripts\python.exe" (
    "%TAI_ROOT%\.venv\Scripts\python.exe" -c "import sys" >nul 2>&1 && set "TAI_PY=%TAI_ROOT%\.venv\Scripts\python.exe"
)
if not defined TAI_PY if exist "%TAI_ROOT%\venv\Scripts\python.exe" (
    "%TAI_ROOT%\venv\Scripts\python.exe" -c "import sys" >nul 2>&1 && set "TAI_PY=%TAI_ROOT%\venv\Scripts\python.exe"
)
if not defined TAI_PY (
    python.exe -c "import sys" >nul 2>&1
    if %errorlevel% equ 0 set "TAI_PY=python.exe"
)
if not defined TAI_PY (
    py.exe -3 -c "import sys" >nul 2>&1
    if %errorlevel% equ 0 (
        set "TAI_PY=py.exe"
        set "TAI_PY_ARGS=-3"
    )
)

if not defined TAI_PY (
    echo [%date% %time%] [BATCH_LAUNCHER] ERROR: No usable Python 3.10+ interpreter found.>>"%TAI_LOG%"
    echo.
    echo ============================================================
    echo [ERROR] No usable Python 3.10+ interpreter was found.
    echo Ensure Python 3.10+ is installed and not only the Windows Store alias.
    echo Diagnostic logged to: "%TAI_LOG%"
    echo ============================================================
    echo.
    if not defined TAI_NO_PAUSE pause
    popd >nul 2>&1
    exit /b 1
)

:: Run launcher preserving full stdout/stderr and exit code
"%TAI_PY%" %TAI_PY_ARGS% -m modules.control_center.desktop_launcher %*
set "LAUNCHER_STATUS=%errorlevel%"

if %LAUNCHER_STATUS% neq 0 (
    echo [%date% %time%] [BATCH_LAUNCHER] ERROR: TAI Control Center exited with code %LAUNCHER_STATUS%.>>"%TAI_LOG%"
    echo.
    echo ============================================================
    echo [ERROR] TAI Control Center launcher exited with code %LAUNCHER_STATUS%.
    echo Startup traceback and error details are shown above and logged in:
    echo   "%TAI_LOG%"
    echo   "%TAI_ROOT%\logs\control_center_server.log"
    echo ============================================================
    echo.
    if not defined TAI_NO_PAUSE pause
    popd >nul 2>&1
    exit /b %LAUNCHER_STATUS%
)

popd >nul 2>&1
exit /b 0
