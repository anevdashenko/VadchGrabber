@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1
if %ERRORLEVEL%==0 (
  py -3 main.py
  goto :eof
)

where python >nul 2>&1
if %ERRORLEVEL%==0 (
  python main.py
  goto :eof
)

echo Python not found. Install Python 3 and ensure it is on PATH.
pause
exit /b 1
