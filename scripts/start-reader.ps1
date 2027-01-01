# Một lệnh trên Windows: cài nếu cần, rồi tự mở phần mềm đọc Page.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Exe = Join-Path $Root ".venv\Scripts\fb-poller.exe"
if (-not (Test-Path $Exe)) {
  python -m venv .venv
  & .\.venv\Scripts\pip.exe install -e .
}

& $Exe meta start @args
