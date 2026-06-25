@echo off
setlocal
cd /d "%~dp0"

REM Debug launcher: opens StateForge in a console so crashes are visible.
REM Also disables the automatic pythonw relaunch so the error stays in this window.
set STATEFORGE_NO_RELAUNCH=1

echo Starting StateForge in debug mode...
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0stateforge.py"
) else (
    python "%~dp0stateforge.py"
)

echo.
echo If StateForge closed or crashed, check stateforge_error.log in this folder.
pause
