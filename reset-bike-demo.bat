@echo off
rem Freyja - puts the bike demo back to its first day: same bike, no customers, no orders. Handy between two takes of a video.
rem Only data\bikes.db and data\website-demo are rebuilt. Your own data (stock.db) is not touched.
cd /d "%~dp0"
echo Close the two black demo windows first (Freyja bike demo, Hollin website).
pause
if exist "data\bikes.db" del "data\bikes.db"
if exist "data\bikes.db" (
  echo The demo is still running: close its two windows, then start this again.
  pause
  exit /b 1
)
if exist "data\bikes.db-wal" del "data\bikes.db-wal"
if exist "data\bikes.db-shm" del "data\bikes.db-shm"
if exist "data\website-demo" rmdir /s /q "data\website-demo"
call start-bike-demo.bat
