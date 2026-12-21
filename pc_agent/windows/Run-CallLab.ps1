# Phân tích ghi âm bằng CPU/RAM/GPU của PC. Đọc pc-call-lab.json ở thư mục repo.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $Root "scripts\pc_call_analyze.py"))) {
    $Root = Split-Path -Parent $PSScriptRoot
}
Set-Location $Root

$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Chưa có .venv — đang tạo và cài requirements.txt"
    py -3 -m venv .venv
    & $venvPy -m pip install -r requirements.txt
}

$config = Join-Path $Root "pc-call-lab.json"
$example = Join-Path $Root "pc-call-lab.example.json"
if (-not (Test-Path $config) -and (Test-Path $example)) {
    Copy-Item $example $config
    Write-Host "Đã tạo pc-call-lab.json từ file mẫu. Sửa recordingsDir rồi chạy lại nếu cần."
}

$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) {
    Write-Error "Chưa thấy ffmpeg trong PATH. Cài ffmpeg rồi chạy lại."
}

if ($env:GHIAM_INSTALL_VOICE -eq "1" -and (Test-Path ".\requirements-voice.txt")) {
    Write-Host "Đang cài gói giọng local requirements-voice.txt"
    & $venvPy -m pip install -r requirements-voice.txt
}

& $venvPy scripts\pc_call_analyze.py --config $config @args
