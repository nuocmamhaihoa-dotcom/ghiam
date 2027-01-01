; Bộ cài Windows — phần mềm PC ghi âm chốt đơn
; Biên dịch: makensis -DSTAGING=... -DOUTFILE=... -DVERSION=... ghiam-pc.nsi

Unicode True
SetCompressor /SOLID lzma
RequestExecutionLevel user

!ifndef STAGING
  !error "Thiếu STAGING"
!endif
!ifndef OUTFILE
  !error "Thiếu OUTFILE"
!endif
!ifndef VERSION
  !define VERSION "0.0.0"
!endif

!include "MUI2.nsh"
!include "FileFunc.nsh"

; Phan mem dang chay se khoa file .pyd, bo cai khong ghi de duoc.
!macro StopRunningApp
  DetailPrint "Dang tat phan mem cu de ghi de file..."
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command "$$ErrorActionPreference=\"SilentlyContinue\"; schtasks /End /TN GhiamCallDesk | Out-Null; Get-CimInstance Win32_Process | Where-Object { ($$_.ExecutablePath -like \"$INSTDIR*\") -or ($$_.CommandLine -like \"*$INSTDIR*\") } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force }; Start-Sleep -Seconds 2"'
!macroend

Name "Phan mem PC ghi am"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\GhiamPC"
InstallDirRegKey HKCU "Software\GhiamPC" "InstallDir"
BrandingText "Ghiam PC ${VERSION}"

!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_NOAUTOCLOSE
!define MUI_FINISHPAGE_RUN "$INSTDIR\MO-PHAN-MEM-PC.vbs"
!define MUI_FINISHPAGE_RUN_TEXT "Mo phan mem ngay"
; Mặc định tick "Mo phan mem ngay" để cài xong là mở.

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Vietnamese"

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=0 "ProductName" "Phan mem PC ghi am"
VIAddVersionKey /LANG=0 "FileDescription" "Bo cai phan mem PC ghi am chot don"
VIAddVersionKey /LANG=0 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=0 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=0 "LegalCopyright" "Ghiam"

Section "Cai dat" SecMain
  !insertmacro StopRunningApp
  SetOutPath "$INSTDIR"
  SetOverwrite on
  AllowSkipFiles off
  File /r "${STAGING}/*"

  CreateDirectory "$SMPROGRAMS\GhiamPC"
  CreateShortCut "$DESKTOP\Phan mem PC ghi am.lnk" "$INSTDIR\MO-PHAN-MEM-PC.vbs" "" "$INSTDIR\MO-PHAN-MEM-PC.vbs" 0 SW_SHOWNORMAL "" "Phan mem PC ghi am"
  CreateShortCut "$SMPROGRAMS\GhiamPC\Phan mem PC ghi am.lnk" "$INSTDIR\MO-PHAN-MEM-PC.vbs"
  CreateShortCut "$SMPROGRAMS\GhiamPC\Go cai dat.lnk" "$INSTDIR\Uninstall.exe"

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\GhiamPC" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\GhiamPC" "Version" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "DisplayName" "Phan mem PC ghi am"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "UninstallString" "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  !insertmacro StopRunningApp
  Delete "$DESKTOP\Phan mem PC ghi am.lnk"
  RMDir /r "$SMPROGRAMS\GhiamPC"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\control_plane"
  RMDir /r "$INSTDIR\pc_agent"
  RMDir /r "$INSTDIR\scripts"
  RMDir /r "$INSTDIR\docs"
  Delete "$INSTDIR\MO-PHAN-MEM-PC.bat"
  Delete "$INSTDIR\MO-PHAN-MEM-PC.vbs"
  Delete "$INSTDIR\CHAY-PHAN-TICH-GHI-AM.bat"
  Delete "$INSTDIR\THEO-DOI-GHI-AM.bat"
  Delete "$INSTDIR\VERSION"
  Delete "$INSTDIR\HUONG-DAN.txt"
  Delete "$INSTDIR\requirements.txt"
  Delete "$INSTDIR\requirements-pc.txt"
  Delete "$INSTDIR\requirements-voice.txt"
  Delete "$INSTDIR\pc-call-lab.example.json"
  ; Giữ pc-call-lab.json, data, logs, .venv của người dùng
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GhiamPC"
  DeleteRegKey HKCU "Software\GhiamPC"
SectionEnd
