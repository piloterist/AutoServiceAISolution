@echo off
rem Installs the video archive into the node and restarts it. Double-click this file.
rem For another disk:  powershell -File Install.ps1 -ArchiveDir D:\ESP-Archive -MaxGb 300
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"
echo.
pause
