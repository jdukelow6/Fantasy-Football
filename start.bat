@echo off
rem Starts the Fantasy Football Analyzer and opens it in your browser.
cd /d "%~dp0"
set "PY="
if exist "%USERPROFILE%\Python312\python.exe" set "PY=%USERPROFILE%\Python312\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
"%PY%" app\server.py %*
pause
