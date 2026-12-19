@echo off
rem Installs and starts the local mirror. Double-click; it asks for administrator rights.
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-Mirror.ps1"
echo.
pause
