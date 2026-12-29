@echo off
setlocal
cd /d "%~dp0"
python -B run.py waves
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Check Python, Vivado and the messages above.
if not "%rc%"=="0" if not defined KV_NONINTERACTIVE pause
exit /b %rc%
