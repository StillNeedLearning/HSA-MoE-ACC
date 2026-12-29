@echo off
setlocal
cd /d "%~dp0"
python -B stream\qst.py demo --jobs 2
set "rc=%errorlevel%"
if not defined KV_NONINTERACTIVE pause
exit /b %rc%
