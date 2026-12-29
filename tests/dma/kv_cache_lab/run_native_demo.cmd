@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
echo Native two-channel demo. Each of 6 steps must match 2048 TMEM results.
echo The seventh test deliberately feeds byte 8 in place of byte 74.
python -B stream\native_compute.py demo --jobs 1
set "rc=%errorlevel%"
if "%rc%"=="0" echo PASS: 12288 final values checked. Injected error caught at TMEM word 512.
if not "%rc%"=="0" echo FAILED: see the last error above.
if not defined KV_NONINTERACTIVE pause
exit /b %rc%
