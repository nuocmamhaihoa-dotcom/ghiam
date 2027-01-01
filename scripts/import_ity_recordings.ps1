# Chạy trên PC Windows (mạng VN). Đặt ITY_USERNAME, ITY_PASSWORD, GHIAM_HUB_URL, GHIAM_TOKEN trước.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Chưa có .venv — tạo venv và pip install -r requirements.txt trước."
}
& .\.venv\Scripts\python.exe scripts\import_ity_recordings.py @args