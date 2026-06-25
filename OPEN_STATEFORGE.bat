@echo off
setlocal
cd /d "%~dp0"

REM Normal launcher: double-click this to open StateForge.
REM It tries the no-console Python launcher first, then falls back safely.

where pyw >nul 2>nul
if %errorlevel%==0 (
    start "StateForge" pyw -3 "%~dp0stateforge.py"
    exit /b
)

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "StateForge" pythonw "%~dp0stateforge.py"
    exit /b
)

where py >nul 2>nul
if %errorlevel%==0 (
    start "StateForge" py -3 "%~dp0stateforge.py"
    exit /b
)

where python >nul 2>nul
if %errorlevel%==0 (
    start "StateForge" python "%~dp0stateforge.py"
    exit /b
)

echo Could not find Python.
echo Install Python 3.11+ from python.org, then run INSTALL_REQUIREMENTS.bat.
pause
