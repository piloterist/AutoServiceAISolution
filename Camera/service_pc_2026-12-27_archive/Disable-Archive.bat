@echo off
rem Turns the video archive off (files stay). Double-click this file.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Disable-Archive.ps1"
echo.
pause
