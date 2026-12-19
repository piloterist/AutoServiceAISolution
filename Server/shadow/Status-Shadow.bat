@echo off
cd /d C:\ESP\shadow
docker compose --env-file .env ps
echo.
echo Backend health:
curl.exe -s http://localhost:8100/health
echo.
echo.
echo Last backend log lines:
docker logs --tail 8 esp-shadow-backend-1
pause
