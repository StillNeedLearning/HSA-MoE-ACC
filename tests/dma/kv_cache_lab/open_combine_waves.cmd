@echo off
setlocal
cd /d "%~dp0"
python -B stream\wave.py open
set "rc=%errorlevel%"
if not "%rc%"=="0" if not defined KV_NONINTERACTIVE pause
exit /b %rc%
