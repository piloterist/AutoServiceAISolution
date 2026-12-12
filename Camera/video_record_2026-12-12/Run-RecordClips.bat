@echo off
rem Record real entries/exits of the bays as short clips. Double-click. 72 hours (3 days) by default.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Run-RecordClips.ps1"
echo.
pause
