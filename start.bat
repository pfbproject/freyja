@echo off
rem Freyja - quick start for developers (customers use Freyja-Setup.exe).
rem Needs Python 3.11+ from python.org. Creates .venv the first time, then opens Freyja.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py) || (set PY=python)
if not exist ".venv\Scripts\python.exe" (
  echo Creating the Python environment, once...
  %PY% -m venv .venv || goto :nopython
)
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || goto :failed
".venv\Scripts\python.exe" launcher.py info
".venv\Scripts\python.exe" launcher.py open
exit /b 0

:nopython
echo Python was not found. Install Python 3.11 or newer from https://www.python.org and run this again,
echo or use the Windows installer Freyja-Setup.exe, which needs nothing else.
pause
exit /b 1

:failed
echo Installing the packages failed - see the messages above.
pause
exit /b 1
