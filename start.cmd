@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run uv sync --locked --extra tha first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 run.py %*
if errorlevel 1 pause
