@echo off
rem FULL REMOVAL of the mirror containers AND its local database copy (the real site is not affected).
echo This removes the mirror and its database copy. Press Ctrl+C to cancel, any key to continue.
pause
cd /d C:\ESP\mirror
docker compose --env-file .env down -v
pause
