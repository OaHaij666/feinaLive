@echo off
setlocal
set "CHECK_THA="
cd /d "%~dp0"
where uv >nul 2>&1
if errorlevel 1 (
  echo Please install uv first. See README.md.
  pause
  exit /b 1
)
choice /C LT /M "Choose L for lightweight or T for THA3 with model download"
if errorlevel 3 goto fail
if errorlevel 2 goto tha
if not errorlevel 1 exit /b 1
uv sync --locked --python 3.12 --inexact || goto fail
goto check
:tha
uv sync --locked --python 3.12 --extra tha --inexact || goto fail
".venv\Scripts\python.exe" -X utf8 scripts\install_tha.py || goto fail
set "CHECK_THA=--tha"
:check
".venv\Scripts\python.exe" -X utf8 scripts\doctor.py %CHECK_THA% || goto fail
echo Ready. Run start.cmd and open http://127.0.0.1:9280/
pause
exit /b 0
:fail
echo Setup failed. Check the preceding error.
pause
exit /b 1
