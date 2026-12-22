@echo off
setlocal
cd /d "%~dp0"
title Phan mem PC ghi am - chot don
echo === Phan mem PC ghi am — chot don ===
echo Mo file nay la du. May tu ket noi, phan tich, theo doi, dong bo va kiem tra ban moi.
echo Giao dien: http://127.0.0.1:8103/
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pc_agent\windows\Start-CallDesk.ps1" %*
if errorlevel 1 (
  echo.
  echo Phan mem dung do loi. Doc dong thong bao o tren.
  pause
)
