@echo off
rem Installs the new bay_tracker.py + watcher.py into the node and restarts it. Double-click this file.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"
echo.
pause
