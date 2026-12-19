@echo off
rem Turns on Windows animation effects for this session (fixes jumping gauge needles in browsers over RDP).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Enable-Animations.ps1"
echo.
pause
