@echo off
rem ROLLBACK / pause: stops the mirror (data stay). The real site is not affected.
cd /d C:\ESP\mirror
docker compose --env-file .env stop
pause
