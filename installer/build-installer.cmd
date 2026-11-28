@echo off
rem Freyja - double-click to build installer\Output\Freyja-Setup-<version>.exe
rem Needs an internet connection the first time (Python and Inno Setup are downloaded).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
echo.
pause
