@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Visual.ps1" %*
if errorlevel 1 (
    echo Visualizer launch failed.
    pause
    exit /b 1
)
