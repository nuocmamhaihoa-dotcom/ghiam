@echo off
setlocal
cd /d "%~dp0"
echo === Phan tich ghi am tren PC ===
echo Doc file ket noi pc-call-lab.json
echo Tai lieu thong so: docs\pc-phan-tich-ghi-am.md
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pc_agent\windows\Run-CallLab.ps1" %*
echo.
pause
