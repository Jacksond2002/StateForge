@echo off
setlocal
cd /d "%~dp0"
echo Installing PyInstaller if needed...
py -3 -m pip install pyinstaller
py -3 -m pip install -r requirements.txt

echo.
echo Building StateForge.exe...
py -3 -m PyInstaller StateForge.spec

if exist "stateforge_config.json" (
    copy /Y "stateforge_config.json" "dist\StateForge\stateforge_config.json" >nul
)

echo.
echo Build finished. Open: dist\StateForge\StateForge.exe
pause
