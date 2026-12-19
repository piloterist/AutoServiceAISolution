@echo off
cd /d C:\ESP\mirror
docker compose --env-file .env up -d
pause
