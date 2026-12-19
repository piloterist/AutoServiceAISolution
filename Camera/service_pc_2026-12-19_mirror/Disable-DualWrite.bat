@echo off
rem Turns the double write off and restarts the node (it then works exactly as before).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Disable-DualWrite.ps1"
echo.
pause
