# Dọn rác trên PC Windows: file tạm cũ, cache trình duyệt, log poller.
# Mặc định chỉ xem trước. -Apply -Yes mới xoá.
[CmdletBinding()]
param(
  [switch]$Apply,
  [switch]$Yes,
  [int]$MinTempHours = 24,
  [int]$LogKeepDays = 7
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path))
$Fb = Join-Path $Root ".venv\Scripts\fb-poller.exe"
if (-not (Test-Path $Fb)) {
  Write-Host "Chưa cài fb-poller. Chạy Install-Agent.ps1 hoặc install.ps1 trước." -ForegroundColor Red
  exit 1
}

$cleanArgs = @(
  "clean",
  "--min-temp-hours", "$MinTempHours",
  "--log-keep-days", "$LogKeepDays"
)
if ($Apply) { $cleanArgs += "--apply" }
if ($Yes) { $cleanArgs += "--yes" }
& $Fb @cleanArgs
exit $LASTEXITCODE
