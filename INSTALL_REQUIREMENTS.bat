@echo off
title StateForge - Install Requirements
cd /d "%~dp0"
echo Installing Python requirements for StateForge...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
echo.
echo Done. You can now run OPEN_STATEFORGE.bat
pause
