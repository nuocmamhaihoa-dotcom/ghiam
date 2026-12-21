@echo off
setlocal
cd /d "%~dp0"
echo === Theo doi thu muc ghi am va phan tich file moi ===
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" scripts\watch_recordings.py %*
) else (
  py -3 scripts\watch_recordings.py %*
)
echo.
pause
