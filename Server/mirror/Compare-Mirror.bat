@echo off
rem Compares the real database and files with the mirror (the real database is only READ).
cd /d C:\ESP\mirror
docker compose --env-file .env run --rm compare
echo.
pause
