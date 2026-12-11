' GM 控制台代理 - 开机静默启动（由「安装开机自启.vbs」复制到启动文件夹）
' 每次开机自动在后台起 proxy.py；已在运行则不重复启动。不弹窗、不弹浏览器。
Option Explicit
On Error Resume Next
Dim WshShell, fso, pyExe, pyScript, logFile, c, http, sh
Set WshShell = WScript.CreateObject("WScript.Shell")
Set fso = WScript.CreateObject("Scripting.FileSystemObject")

pyScript = "C:\Users\onemt\WorkBuddy\开活动，热更\gm-console\proxy.py"
logFile  = "C:\Users\onemt\WorkBuddy\开活动，热更\gm-console\proxy.log"
If Not fso.FileExists(pyScript) Then WScript.Quit

' 已在运行则不重复启动（同步探活，未监听会立即失败）
Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
http.setProxy 0
http.setTimeouts 1500, 1500, 1500, 1500
http.open "GET", "http://127.0.0.1:8899/health", False
http.send
If Err.Number = 0 And http.Status = 200 Then WScript.Quit
Err.Clear

Dim candidates(6)
candidates(0) = "C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe"
candidates(1) = "C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe"
candidates(2) = "C:\Users\onemt\AppData\Local\Programs\Python\Python38\python.exe"
candidates(3) = "C:\Users\onemt\AppData\Local\Programs\Python\Python312\python.exe"
candidates(4) = "C:\Python311\python.exe"
candidates(5) = "C:\Python312\python.exe"
candidates(6) = "C:\Python38\python.exe"
pyExe = ""
For c = 0 To UBound(candidates)
  If fso.FileExists(candidates(c)) Then
    pyExe = candidates(c)
    Exit For
  End If
Next
If pyExe = "" Then WScript.Quit

' 后台隐藏窗口启动，输出追加到 proxy.log
sh = "cmd" & " /c " & """" & pyExe & """ """ & pyScript & """ --port 8899 >> """ & logFile & """ 2>&1"
WshShell.Run sh, 0, False
