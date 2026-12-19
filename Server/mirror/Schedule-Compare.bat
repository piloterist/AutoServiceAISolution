@echo off
rem Registers the nightly mirror comparison (04:00). Double-click; it asks for administrator rights.
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-CompareTask.ps1"
echo.
pause
