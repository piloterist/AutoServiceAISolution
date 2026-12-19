@echo off
rem FULL REMOVAL of the shadow containers AND its database (the real site and the mirror are not affected).
echo This removes the shadow backend and its database copy. Press Ctrl+C to cancel, any key to continue.
pause
cd /d C:\ESP\shadow
docker compose --env-file .env down -v
pause
