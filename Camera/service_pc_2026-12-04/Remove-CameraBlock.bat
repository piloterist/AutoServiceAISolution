@echo off
rem Removes the stale cam6 block from bays.toml and restarts the node. Double-click.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Remove-CameraBlock.ps1" -Id cam6
echo.
pause
