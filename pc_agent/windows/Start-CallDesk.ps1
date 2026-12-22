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

$logDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "start-calldesk.log"

function Write-Log([string]$Message) {
  $line = ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message)
  Write-Host $Message
  Add-Content -Path $logFile -Value $line -Encoding UTF8
}

function Invoke-Native([string]$File, [string[]]$Args) {
  & $File @Args
  if ($null -eq $LASTEXITCODE) { return 0 }
  return [int]$LASTEXITCODE
}

try {
  Write-Log "Bat dau mo phan mem tai $Root"
  $port = 8103
  $config = Join-Path $Root "pc-call-lab.json"
  $example = Join-Path $Root "pc-call-lab.example.json"
  if (-not (Test-Path $config) -and (Test-Path $example)) {
    Copy-Item $example $config
    Write-Log "Da tao pc-call-lab.json tu file mau."
  }
  if (Test-Path $config) {
    try {
      $cfg = Get-Content $config -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($cfg.pcPort) { $port = [int]$cfg.pcPort }
      if (-not $cfg.hubUrl) {
        $cfg | Add-Member -NotePropertyName hubUrl -NotePropertyValue "http://14.225.198.188:8088" -Force
        $cfg | ConvertTo-Json -Depth 8 | Set-Content -Path $config -Encoding UTF8
        Write-Log "Da dien hubUrl mac dinh vao pc-call-lab.json"
      }
    } catch {
      Write-Log "Khong doc duoc pc-call-lab.json — dung cong $port"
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
    $uvicorn = Join-Path $Root "runtime\python\Lib\site-packages\uvicorn"
    $numpy = Join-Path $Root "runtime\python\Lib\site-packages\numpy"
    if (-not ((Test-Path $fastapi) -and (Test-Path $uvicorn) -and (Test-Path $numpy))) {
      $wheels = Join-Path $Root "runtime\wheels"
      $getPip = Join-Path $Root "runtime\get-pip.py"
      Write-Log "Dang cai thu vien vao Python di kem bo cai..."
      if (Test-Path $getPip) {
        if (Test-Path $wheels) {
          $code = Invoke-Native $embedPy @($getPip, "--no-warn-script-location", "--no-index", "--find-links", $wheels)
        }
        $pipDir = Join-Path $Root "runtime\python\Lib\site-packages\pip"
        if (($code -ne 0) -or -not (Test-Path $pipDir)) {
          $code = Invoke-Native $embedPy @($getPip, "--no-warn-script-location")
        }
        if ($code -ne 0) { throw "Cai pip that bai (ma $code)." }
      }
      if (Test-Path $wheels) {
        $code = Invoke-Native $embedPy @("-m", "pip", "install", "--no-index", "--find-links", $wheels, "-r", $req)
      } else {
        $code = Invoke-Native $embedPy @("-m", "pip", "install", "-r", $req)
      }
      if ($code -ne 0) { throw "Cai thu vien that bai (ma $code)." }
    }
    $venvPy = $embedPy
  } elseif (-not (Test-Path $venvPy)) {
    Write-Log "Chua co .venv — dang tao va cai $req"
    py -3 -m venv .venv
    if (-not (Test-Path $venvPy)) {
      python -m venv .venv
    }
    if (-not (Test-Path $venvPy)) { throw "Khong tao duoc .venv. Cai Python 3.11+ roi mo lai." }
    $code = Invoke-Native $venvPy @("-m", "pip", "install", "-r", $req)
    if ($code -ne 0) { throw "Cai thu vien that bai (ma $code)." }
  }

  if (-not (Test-Path $venvPy)) { throw "Khong thay python.exe de chay phan mem." }

  $probe = Invoke-Native $venvPy @("-c", "import fastapi, uvicorn, httpx, numpy, pydantic")
  if ($probe -ne 0) { throw "Python chua import duoc thu vien. Xem logs\start-calldesk.log" }

  if ($env:GHIAM_INSTALL_VOICE -eq "1" -and (Test-Path (Join-Path $Root "requirements-voice.txt"))) {
    Write-Log "Dang cai goi giong local requirements-voice.txt"
    Invoke-Native $venvPy @("-m", "pip", "install", "-r", "requirements-voice.txt") | Out-Null
  }

  $ffmpegBin = Join-Path $Root "runtime\ffmpeg\bin"
  $ffmpegExe = Join-Path $ffmpegBin "ffmpeg.exe"
  if (Test-Path $ffmpegExe) {
    $env:PATH = "$ffmpegBin;" + $env:PATH
  }
  $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
  if (-not $ffmpeg) {
    Write-Log "Chua thay ffmpeg — dang tai ban Windows..."
    $zip = Join-Path $env:TEMP "ghiam-ffmpeg-essentials.zip"
    $extract = Join-Path $Root "runtime\ffmpeg-extract"
    try {
      [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
      Invoke-WebRequest -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip -UseBasicParsing
      if (Test-Path $extract) { Remove-Item $extract -Recurse -Force }
      Expand-Archive -Path $zip -DestinationPath $extract -Force
      $found = Get-ChildItem -Path $extract -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
      if ($found) {
        New-Item -ItemType Directory -Force -Path $ffmpegBin | Out-Null
        Copy-Item $found.FullName (Join-Path $ffmpegBin "ffmpeg.exe") -Force
        $probeExe = Join-Path $found.Directory.FullName "ffprobe.exe"
        if (Test-Path $probeExe) { Copy-Item $probeExe (Join-Path $ffmpegBin "ffprobe.exe") -Force }
        $env:PATH = "$ffmpegBin;" + $env:PATH
        Write-Log "Da cai ffmpeg vao runtime\ffmpeg\bin"
      } else {
        Write-Log "Goi ffmpeg khong co ffmpeg.exe"
      }
    } catch {
      Write-Log ("Chua tai duoc ffmpeg: " + $_.Exception.Message)
    }
  } else {
    Write-Log "ffmpeg san sang"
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
      Write-Log "Da dang ky tu chay khi dang nhap Windows ($taskName)."
    } catch {
      Write-Log ("Khong dang ky duoc tac vu tu chay: " + $_.Exception.Message)
    }
  }

  $url = "http://127.0.0.1:$port/"
  if (Test-LocalPort $port) {
    Write-Log "Phan mem da chay tai $url"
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

  Write-Log "Dang mo phan mem — moi viec chay tu dong."
  & $venvPy -m control_plane.pc_app
  $code = 0
  if ($null -ne $LASTEXITCODE) { $code = [int]$LASTEXITCODE }
  if ($code -ne 0) { throw "Phan mem thoat voi ma $code" }
  exit 0
} catch {
  Write-Log ("LOI: " + $_.Exception.Message)
  exit 1
}
