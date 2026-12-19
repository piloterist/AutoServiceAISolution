@echo off
rem Reloads the shadow database from the cloud one (everything written in the shadow is lost) and restarts it.
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
cd /d C:\ESP\shadow
docker compose --env-file .env stop backend frontend
docker compose --env-file .env up -d postgres
docker compose --env-file .env run --rm loader
if errorlevel 1 goto failed
docker compose --env-file .env run --rm migrate
if errorlevel 1 goto failed
docker compose --env-file .env up -d backend frontend
echo Done.
pause
exit /b 0
:failed
echo FAILED - see the text above.
pause
