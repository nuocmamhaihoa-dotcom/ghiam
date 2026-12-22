@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0MO-PHAN-MEM-PC.vbs" (
  wscript //nologo "%~dp0MO-PHAN-MEM-PC.vbs" %*
  exit /b %ERRORLEVEL%
)
powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0pc_agent\windows\Start-CallDesk.ps1" %*
exit /b %ERRORLEVEL%
