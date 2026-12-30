@echo off
rem Windows: double-click to open the app.
cd /d "%~dp0"
if not exist env\Scripts\python.exe (
  echo Not installed yet. Please read SETUP.md
  pause
  exit /b 1
)
env\Scripts\python.exe -B server.py --open
if errorlevel 1 pause
