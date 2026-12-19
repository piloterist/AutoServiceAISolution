@echo off
cd /d C:\ESP\mirror
docker compose --env-file .env ps
echo.
echo Last refresh:
type status\status.json
echo.
echo.
docker logs --tail 5 esp-mirror-refresher-1
pause
