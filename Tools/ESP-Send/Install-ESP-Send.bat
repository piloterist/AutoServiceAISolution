@echo off
rem ESP Send installer: double-click. No administrator rights needed.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-ESP-Send.ps1"
echo.
pause
