' Mo phan mem PC khong hien cua so den.
Option Explicit
Dim sh, fso, root, cmd, code, extra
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
  MsgBox "Phan mem chua mo duoc." & vbCrLf & "Mo file logs\start-calldesk.log trong thu muc cai de xem loi.", 16, "Phan mem PC ghi am"
End If
WScript.Quit code
