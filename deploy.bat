@echo off
rem One command to deploy / update Olivander on Windows. Double-click this file, or run:  deploy.bat
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setting up Python environment, this takes a minute the first time...
  py -3.12 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 (
    echo Could not create the Python environment. Install Python 3.12 from python.org and tick "Add python.exe to PATH".
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
)
".venv\Scripts\python.exe" setup_deploy.py
pause
