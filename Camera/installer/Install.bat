@echo off
rem Start of the ESP Camera node installation. Double-click this file.
rem ASCII only on purpose: cmd does not handle Cyrillic in .bat files reliably.
title ESP Camera - installer
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set EXITCODE=%ERRORLEVEL%
echo.
if not "%EXITCODE%"=="0" (
  echo Installer finished with code %EXITCODE%. See the log folder: C:\ESP-Camera\logs
)
pause
exit /b %EXITCODE%
