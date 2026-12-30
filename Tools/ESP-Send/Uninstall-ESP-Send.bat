@echo off
rem Removes ESP Send for the current user.
reg delete "HKCU\Software\Classes\espsend" /f
rmdir /s /q "%LOCALAPPDATA%\ESP-Send"
echo ESP Send removed.
pause
