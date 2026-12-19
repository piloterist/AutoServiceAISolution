@echo off
cd /d C:\ESP\mirror
docker compose --env-file .env ps
echo.
echo Last refresh:
type status\status.json
echo.
echo.
echo Database refresher:
docker logs --tail 3 esp-mirror-refresher-1
echo.
echo File copy from Yandex.Disk (storage-sync):
docker logs --tail 5 esp-mirror-storage-sync-1
echo.
echo Files in C:\ESP\storage:
dir /s /b C:\ESP\storage 2>nul | find /c /v ""
pause
