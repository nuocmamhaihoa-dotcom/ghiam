' Mo phan mem PC khong hien cua so den.
Option Explicit
Dim sh, fso, root, cmd, code, extra, logPath, logText, lines, i, startAt, detail
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = root
extra = ""
If WScript.Arguments.Count > 0 Then
  extra = " " & WScript.Arguments.Item(0)
End If
cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & root & "\pc_agent\windows\Start-CallDesk.ps1""" & extra
code = sh.Run(cmd, 0, True)
If code <> 0 Then
  detail = "Phan mem chua mo duoc."
  logPath = root & "\logs\start-calldesk.log"
  If fso.FileExists(logPath) Then
    logText = fso.OpenTextFile(logPath, 1).ReadAll
    lines = Split(Replace(logText, vbCr, ""), vbLf)
    startAt = 0
    If UBound(lines) > 8 Then startAt = UBound(lines) - 8
    For i = startAt To UBound(lines)
      If Len(Trim(lines(i))) > 0 Then detail = detail & vbCrLf & lines(i)
    Next
  Else
    detail = detail & vbCrLf & "Chua co logs\start-calldesk.log"
  End If
  MsgBox detail, 16, "Phan mem PC ghi am"
End If
WScript.Quit code
