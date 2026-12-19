@echo off
rem Updates the mirror and the shadow to the latest code (downloads it, builds, restarts, goes back by itself on failure).
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
if not exist C:\ESP\update mkdir C:\ESP\update
copy /y "%~dp0Update-Server.ps1" C:\ESP\update\Update-Server.ps1 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\ESP\update\Update-Server.ps1"
echo.
pause
