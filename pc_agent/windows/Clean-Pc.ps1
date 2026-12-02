# Dọn rác trên PC Windows: file tạm cũ, cache trình duyệt, log poller.
# Mặc định chỉ xem trước. -Apply -Yes mới xoá.
[CmdletBinding()]
param(
  [switch]$Apply,
  [switch]$Yes,
  [switch]$WhenLow,
  [switch]$NoQuarantine,
  [switch]$Vacuum,
  [switch]$System,
  [string]$Only = "",
  [string]$Skip = "",
  [ValidateRange(24, 87600)]
  [int]$MinTempHours = 24,
  [ValidateRange(7, 3650)]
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
if ($WhenLow) { $cleanArgs += "--when-low" }
if ($NoQuarantine) { $cleanArgs += "--no-quarantine" }
if ($Vacuum) { $cleanArgs += "--vacuum" }
if ($System) { $cleanArgs += "--system" }
if ($Only) { $cleanArgs += @("--only", $Only) }
if ($Skip) { $cleanArgs += @("--skip", $Skip) }
& $Fb @cleanArgs
exit $LASTEXITCODE
