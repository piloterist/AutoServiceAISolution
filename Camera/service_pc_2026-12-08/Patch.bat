@echo off
rem Patches the installed node (bay_tracker.py) and restarts it. Double-click this file.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Patch.ps1"
echo.
pause
