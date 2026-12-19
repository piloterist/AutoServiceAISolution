@echo off
rem Stops the shadow backend and site (data stay). The real site and the mirror are not affected.
cd /d C:\ESP\shadow
docker compose --env-file .env stop
pause
