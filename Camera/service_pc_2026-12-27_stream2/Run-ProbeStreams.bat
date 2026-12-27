@echo off
rem Measure main (stream1) and second (stream2) stream bitrate of every camera, 60 s each. Double-click.
cd /d C:\ESP-Camera\app
..\python\python.exe probe_streams.py 60
echo.
pause
