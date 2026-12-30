@echo off
rem Freyja - the bike demo: Freyja with the fictional bike maker Hollin, and Hollin's website next to it.
rem Its data is data\bikes.db. Your own data (stock.db) is not touched.
cd /d "%~dp0"
rem A demo left open would keep the old version on the same address: stop it first (only Python, only on 8010 and 8090).
powershell -NoProfile -Command "Get-NetTCPConnection -State Listen -LocalPort 8010,8090 -ErrorAction SilentlyContinue | ForEach-Object { Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue } | Where-Object { $_.ProcessName -like 'python*' } | Stop-Process -Force"
timeout /t 2 /nobreak >nul
where py >nul 2>nul && (set PY=py) || (set PY=python)
if not exist ".venv\Scripts\python.exe" (
  echo Creating the Python environment, once...
  %PY% -m venv .venv || goto :failed
)
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt httpx || goto :failed
rem Makes the demo, or gives an older one the new options and pictures. Quotes and orders stay.
".venv\Scripts\python.exe" backend\demo_bikes.py --refresh || goto :failed
start "Hollin website - close to stop" ".venv\Scripts\python.exe" website\site_server.py
set "SM_DB=%~dp0data\bikes.db"
cd backend
start "Freyja bike demo - close to stop" "..\.venv\Scripts\python.exe" -m uvicorn main:app --port 8010
timeout /t 6 /nobreak >nul
start "" http://localhost:8010
start "" http://localhost:8090
exit /b 0

:failed
echo.
echo It did not start - see the messages above.
pause
exit /b 1
