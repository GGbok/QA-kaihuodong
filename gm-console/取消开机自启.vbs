' ============================================================
' GM 控制台代理 · 取消开机自启
' 双击运行：删除「启动」文件夹里的静默启动脚本。
' 只取消自启，不影响当前已运行的代理。
' ============================================================
Option Explicit
On Error Resume Next
Dim WshShell, fso, startup, dst
Set WshShell = WScript.CreateObject("WScript.Shell")
Set fso = WScript.CreateObject("Scripting.FileSystemObject")

startup = WshShell.SpecialFolders("Startup")
If startup = "" Then
  startup = WshShell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Windows\Start Menu\Programs\Startup"
End If
dst = fso.BuildPath(startup, "GMConsoleProxy.vbs")

If fso.FileExists(dst) Then
  fso.DeleteFile dst, True
  If Err.Number <> 0 Then
    MsgBox "删除失败：" & Err.Description, vbCritical, "取消开机自启"
  Else
    MsgBox "已取消开机自启。以后开机不会自动启动代理。" & vbCrLf & _
           "（当前若已在运行，代理仍可用；想停掉它可运行「停止代理.vbs」）", vbInformation, "取消开机自启"
  End If
Else
  MsgBox "开机自启未安装，无需取消。", vbInformation, "取消开机自启"
End If
