@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
python -B stream\check_stream.py --quick
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Verification failed. Read the last message above.
if not defined KV_NONINTERACTIVE pause
exit /b %rc%
