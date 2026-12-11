' ============================================================
' GM 控制台代理 · 一键安装开机自启
' 双击运行：把静默启动脚本复制到「启动」文件夹，以后每次开机自动起代理。
' 需要管理员权限？不需要，当前用户的启动文件夹即可。
' 取消：双击同目录的「取消开机自启.vbs」。
' ============================================================
Option Explicit
On Error Resume Next
Dim WshShell, fso, here, startup, src, dst, pyw, ok

Set WshShell = WScript.CreateObject("WScript.Shell")
Set fso = WScript.CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)

startup = WshShell.SpecialFolders("Startup")
If startup = "" Then
  startup = WshShell.ExpandEnvironmentStrings("%APPDATA%") & "\Microsoft\Windows\Start Menu\Programs\Startup"
End If
dst = fso.BuildPath(startup, "GMConsoleProxy.vbs")
src = fso.BuildPath(here, "_GMConsoleProxy_autostart.vbs")

If Not fso.FileExists(src) Then
  MsgBox "找不到 _GMConsoleProxy_autostart.vbs，请保持脚本文件完整。", vbCritical, "安装开机自启"
  WScript.Quit 1
End If

If fso.FileExists(dst) Then
  Dim ans
  ans = MsgBox("开机自启似乎已经安装过了。" & vbCrLf & "要重新安装（覆盖）吗？", vbYesNo + vbQuestion, "安装开机自启")
  If ans = vbNo Then WScript.Quit 0
End If

fso.CopyFile src, dst, True
If Err.Number <> 0 Then
  MsgBox "安装失败：" & Err.Description, vbCritical, "安装开机自启"
  WScript.Quit 1
End If

MsgBox "已安装开机自启。" & vbCrLf & vbCrLf & _
       "以后每次开机，会在后台自动启动代理（不弹窗、不弹浏览器）。" & vbCrLf & _
       "想取消时，双击运行「取消开机自启.vbs」即可。" & vbCrLf & vbCrLf & _
       "启动文件夹：" & startup, vbInformation, "安装开机自启"
