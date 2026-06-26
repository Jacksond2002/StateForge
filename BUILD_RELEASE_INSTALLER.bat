@echo off
setlocal
cd /d "%~dp0"

echo Building StateForge release installer...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0packaging\build_release.ps1" -InstallTools

echo.
pause
