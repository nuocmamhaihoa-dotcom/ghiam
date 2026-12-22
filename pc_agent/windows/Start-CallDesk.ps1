# Mot phan mem PC: mo la tu chay phan tich, theo doi, dong bo hub, cap nhat ban moi.
[CmdletBinding()]
param(
  [switch]$NoBrowser,
  [switch]$SkipTask
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $Root "control_plane\pc_app.py"))) {
  $Root = Split-Path -Parent $PSScriptRoot
}
Set-Location $Root

$port = 8103
$config = Join-Path $Root "pc-call-lab.json"
$example = Join-Path $Root "pc-call-lab.example.json"
if (-not (Test-Path $config) -and (Test-Path $example)) {
  Copy-Item $example $config
  Write-Host "Da tao pc-call-lab.json tu file mau. Sua recordingsDir va hubUrl neu can."
}
if (Test-Path $config) {
  try {
    $cfg = Get-Content $config -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.pcPort) { $port = [int]$cfg.pcPort }
  } catch {
    Write-Host "Khong doc duoc pc-call-lab.json — dung cong $port"
  }
}

function Test-LocalPort([int]$ListenPort) {
  try {
    $client = New-Object System.Net.Sockets.TcpClient
    $iar = $client.BeginConnect("127.0.0.1", $ListenPort, $null, $null)
    $ok = $iar.AsyncWaitHandle.WaitOne(400)
    if ($ok -and $client.Connected) {
      $client.Close()
      return $true
    }
    $client.Close()
  } catch { }
  return $false
}

$req = Join-Path $Root "requirements-pc.txt"
if (-not (Test-Path $req)) { $req = Join-Path $Root "requirements.txt" }
$embedPy = Join-Path $Root "runtime\python\python.exe"
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $embedPy) {
  $fastapi = Join-Path $Root "runtime\python\Lib\site-packages\fastapi"
  if (-not (Test-Path $fastapi)) {
    $wheels = Join-Path $Root "runtime\wheels"
    $getPip = Join-Path $Root "runtime\get-pip.py"
    Write-Host "Dang cai thu vien vao Python di kem bo cai..."
    if (Test-Path $getPip) {
      if (Test-Path $wheels) {
        & $embedPy $getPip --no-warn-script-location --no-index --find-links $wheels
      }
      if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $Root "runtime\python\Lib\site-packages\pip"))) {
        & $embedPy $getPip --no-warn-script-location
      }
    }
    if (Test-Path $wheels) {
      & $embedPy -m pip install --no-index --find-links $wheels -r $req
    } else {
      & $embedPy -m pip install -r $req
    }
  }
  $venvPy = $embedPy
} elseif (-not (Test-Path $venvPy)) {
  Write-Host "Chua co .venv — dang tao va cai $req"
  py -3 -m venv .venv
  if (-not (Test-Path $venvPy)) {
    python -m venv .venv
  }
  & $venvPy -m pip install -r $req
}

if ($env:GHIAM_INSTALL_VOICE -eq "1" -and (Test-Path (Join-Path $Root "requirements-voice.txt"))) {
  Write-Host "Dang cai goi giong local requirements-voice.txt"
  & $venvPy -m pip install -r requirements-voice.txt
}

$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) {
  Write-Host "CANH BAO: Chua thay ffmpeg trong PATH. Phan mem van mo; phan tich ghi am se doi khi da cai ffmpeg." -ForegroundColor Yellow
}

if (-not $SkipTask) {
  $taskName = "GhiamCallDesk"
  $ps1 = Join-Path $PSScriptRoot "Start-CallDesk.ps1"
  $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$ps1`" -SkipTask"
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
  $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
  try {
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "Da dang ky tu chay khi dang nhap Windows ($taskName)."
  } catch {
    Write-Host "Khong dang ky duoc tac vu tu chay: $($_.Exception.Message)"
  }
}

$url = "http://127.0.0.1:$port/"
if (Test-LocalPort $port) {
  Write-Host "Phan mem da chay tai $url"
  if (-not $NoBrowser) { Start-Process $url }
  exit 0
}

if ($NoBrowser) {
  $env:PC_SOFTWARE_OPEN_BROWSER = "0"
} else {
  $env:PC_SOFTWARE_OPEN_BROWSER = "1"
}
$env:PC_SOFTWARE_AUTOSTART = "1"
$env:GHIAM_PC_PORT = "$port"

Write-Host "Dang mo phan mem — moi viec chay tu dong."
& $venvPy -m control_plane.pc_app
