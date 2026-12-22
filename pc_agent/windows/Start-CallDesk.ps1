# Mot phan mem PC: mo la tu chay phan tich, theo doi, dong bo hub, cap nhat ban moi.
# ASCII + UTF-8 BOM + CRLF so Windows PowerShell 5.1 parses this file.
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
$appLog = Join-Path $logDir "pc-app.log"

function Write-Log([string]$Message) {
  $line = ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message)
  Add-Content -Path $logFile -Value $line -Encoding ASCII
}

function Quote-Arg([string]$Value) {
  if ($null -eq $Value) { return '""' }
  if ($Value -notmatch '[\s"]') { return $Value }
  return ('"' + ($Value -replace '"', '\"') + '"')
}

function Invoke-Native([string]$File, [string[]]$ArgumentList) {
  $quoted = @()
  foreach ($arg in $ArgumentList) { $quoted += (Quote-Arg $arg) }
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $File
  $psi.Arguments = ($quoted -join " ")
  $psi.WorkingDirectory = $Root
  $psi.UseShellExecute = $false
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.CreateNoWindow = $true
  $proc = [System.Diagnostics.Process]::Start($psi)
  $stdout = $proc.StandardOutput.ReadToEnd()
  $stderr = $proc.StandardError.ReadToEnd()
  $proc.WaitForExit()
  if ($stdout) { Add-Content -Path $logFile -Value $stdout.TrimEnd() -Encoding ASCII }
  if ($stderr) { Add-Content -Path $logFile -Value $stderr.TrimEnd() -Encoding ASCII }
  return [int]$proc.ExitCode
}

function Test-Health([int]$ListenPort) {
  try {
    $req = [System.Net.HttpWebRequest]::Create(("http://127.0.0.1:{0}/health" -f $ListenPort))
    $req.Timeout = 2000
    $req.ReadWriteTimeout = 2000
    $resp = $req.GetResponse()
    $ok = ([int]$resp.StatusCode -eq 200)
    $resp.Close()
    return $ok
  } catch {
    return $false
  }
}

function Test-Imports([string]$PythonExe) {
  $probe = Join-Path $PSScriptRoot "probe_imports.py"
  if (-not (Test-Path $probe)) {
    Write-Log "Thieu probe_imports.py"
    return $false
  }
  $code = Invoke-Native $PythonExe @($probe)
  return ($code -eq 0)
}

function Open-AppWindow([string]$Url) {
  $candidates = @(
    (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"),
    (Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe"),
    (Join-Path $env:LOCALAPPDATA "Microsoft\Edge\Application\msedge.exe"),
    (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe")
  )
  foreach ($exe in $candidates) {
    if ($exe -and (Test-Path $exe)) {
      try {
        Start-Process -FilePath $exe -ArgumentList @("--app=$Url", "--new-window")
        return
      } catch {
        Write-Log ("Khong mo duoc cua so app: " + $_.Exception.Message)
      }
    }
  }
  try {
    Start-Process $Url
  } catch {
    Write-Log ("Khong mo duoc trinh duyet: " + $_.Exception.Message)
  }
}

function Start-HiddenPython([string]$PythonExe) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $PythonExe
  $psi.Arguments = "-m control_plane.pc_app"
  $psi.WorkingDirectory = $Root
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  return [System.Diagnostics.Process]::Start($psi)
}

function Ensure-EmbedPath() {
  $pth = Join-Path $Root "runtime\python\python312._pth"
  if (-not (Test-Path $pth)) { return }
  $text = Get-Content $pth -Raw -ErrorAction SilentlyContinue
  if ($text -and ($text -notmatch [regex]::Escape("..\.."))) {
    $lines = @(
      "python312.zip",
      ".",
      "Lib\site-packages",
      "..\..",
      "import site"
    )
    Set-Content -Path $pth -Value $lines -Encoding ASCII
    Write-Log "Da them thu muc cai vao python312._pth"
  }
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
    } catch {
      Write-Log "Khong doc duoc pc-call-lab.json, dung cong $port"
    }
  }

  $req = Join-Path $Root "requirements-pc.txt"
  if (-not (Test-Path $req)) { $req = Join-Path $Root "requirements.txt" }
  $embedPy = Join-Path $Root "runtime\python\python.exe"
  $venvPy = Join-Path $Root ".venv\Scripts\python.exe"
  $env:PYTHONPATH = $Root

  if (Test-Path $embedPy) {
    Ensure-EmbedPath
    $venvPy = $embedPy
    Write-Log "Dung Python di kem bo cai"
    if (-not (Test-Imports $venvPy)) {
      $wheels = Join-Path $Root "runtime\wheels"
      $getPip = Join-Path $Root "runtime\get-pip.py"
      Write-Log "Thu vien chua san sang, dang cai..."
      $pipDir = Join-Path $Root "runtime\python\Lib\site-packages\pip"
      if ((Test-Path $getPip) -and -not (Test-Path $pipDir)) {
        $pipArgs = @($getPip, "--no-warn-script-location")
        if (Test-Path $wheels) {
          $pipArgs = @($getPip, "--no-warn-script-location", "--no-index", "--find-links", $wheels)
        }
        $code = Invoke-Native $embedPy $pipArgs
        if (($code -ne 0) -and (Test-Path $wheels)) {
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
    } else {
      Write-Log "Thu vien da san sang"
    }
  } elseif (-not (Test-Path $venvPy)) {
    Write-Log "Chua co .venv, dang tao va cai $req"
    py -3 -m venv .venv
    if (-not (Test-Path $venvPy)) { python -m venv .venv }
    if (-not (Test-Path $venvPy)) { throw "Khong tao duoc .venv. Cai Python 3.11+ roi mo lai." }
    $code = Invoke-Native $venvPy @("-m", "pip", "install", "-r", $req)
    if ($code -ne 0) { throw "Cai thu vien that bai (ma $code)." }
  }

  if (-not (Test-Path $venvPy)) { throw "Khong thay python.exe de chay phan mem." }
  if (-not (Test-Imports $venvPy)) { throw "Python chua import duoc thu vien. Xem logs\start-calldesk.log" }

  $ffmpegBin = Join-Path $Root "runtime\ffmpeg\bin"
  $ffmpegExe = Join-Path $ffmpegBin "ffmpeg.exe"
  if (Test-Path $ffmpegExe) {
    $env:PATH = "$ffmpegBin;" + $env:PATH
    Write-Log "ffmpeg san sang"
  } else {
    Write-Log "Chua thay ffmpeg trong bo cai"
  }

  if (-not $SkipTask) {
    $taskName = "GhiamCallDesk"
    $vbs = Join-Path $Root "MO-PHAN-MEM-PC.vbs"
    try {
      $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//nologo `"$vbs`" -SkipTask"
      $trigger = New-ScheduledTaskTrigger -AtLogOn
      $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
      $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
      Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
      Write-Log "Da dang ky tu chay khi dang nhap Windows."
    } catch {
      Write-Log ("Khong dang ky duoc tac vu tu chay: " + $_.Exception.Message)
    }
  }

  $url = "http://127.0.0.1:$port/"
  if (-not (Test-Health $port)) {
    $env:PC_SOFTWARE_OPEN_BROWSER = "0"
    $env:PC_SOFTWARE_AUTOSTART = "1"
    $env:GHIAM_PC_PORT = "$port"
    Write-Log "Dang mo phan mem, moi viec chay tu dong."
    $server = Start-HiddenPython $venvPy
    if ($null -eq $server) { throw "Khong khoi dong duoc python.exe" }
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
      if (Test-Health $port) { break }
      if ($server.HasExited) { throw "Phan mem thoat som. Xem logs\pc-app.log" }
      Start-Sleep -Milliseconds 400
    }
    if (-not (Test-Health $port)) { throw "Phan mem khong mo duoc cong $port. Xem logs\pc-app.log" }
  } else {
    Write-Log "Phan mem da chay tai $url"
  }

  if (-not $NoBrowser) { Open-AppWindow $url }
  Write-Log "Da mo cua so phan mem tai $url"
  exit 0
} catch {
  Write-Log ("LOI: " + $_.Exception.Message)
  exit 1
}
