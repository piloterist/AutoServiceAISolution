@echo off
cd /d C:\ESP\shadow
docker compose --env-file .env up -d postgres backend frontend
pause
