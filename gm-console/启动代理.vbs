' ============================================================
' GM 控制台 —— 本地代理：一个脚本搞定 启动 / 重启 / 打开页面
'
' 双击本文件：
'   · 没在跑        -> 直接后台启动，并打开 http://127.0.0.1:8899/
'   · 已经在跑      -> 弹窗问：停止并重启（换新代码）/ 只打开页面 / 取消
'
' 停止：双击「停止代理.vbs」
' ============================================================
Option Explicit

Dim WshShell, fso
Set WshShell = WScript.CreateObject("WScript.Shell")
Set fso = WScript.CreateObject("Scripting.FileSystemObject")

Dim here, pyScript, pyExe, logFile, PORT
here = fso.GetParentFolderName(WScript.ScriptFullName)
pyScript = fso.BuildPath(here, "proxy.py")
logFile = fso.BuildPath(here, "proxy.log")
PORT = 8899

' ---------- 1. 找 python.exe（优先 WorkBuddy 内置 Python，其次系统 Python、PATH） ----------
Dim candidates(7), c
candidates(0) = "C:\Users\onemt\.workbuddy\binaries\python\versions\3.13.12\python.exe"
candidates(1) = "C:\Users\onemt\AppData\Local\Programs\Python\Python311\python.exe"
candidates(2) = "C:\Users\onemt\AppData\Local\Programs\Python\Python38\python.exe"
candidates(3) = "C:\Python311\python.exe"
candidates(4) = "C:\Python38\python.exe"
candidates(5) = "C:\Python312\python.exe"
candidates(6) = "C:\Users\onemt\AppData\Local\Programs\Python\Python312\python.exe"

pyExe = ""
For c = 0 To UBound(candidates)
  If fso.FileExists(candidates(c)) Then
    pyExe = candidates(c)
    Exit For
  End If
Next
If pyExe = "" Then
  On Error Resume Next
  pyExe = WshShell.Exec("where python").StdOut.ReadLine()
  If pyExe = "" Then pyExe = WshShell.Exec("where pythonw").StdOut.ReadLine()
  On Error GoTo 0
End If

If pyExe = "" Then
  MsgBox "没找到 Python：请安装 Python 3，或把 python.exe 路径加到本文件的 candidates 列表里。", vbCritical, "GM 控制台 · 启动失败"
  WScript.Quit 1
End If
If Not fso.FileExists(pyScript) Then
  MsgBox "找不到 proxy.py：请把本脚本放在 gm-console 目录下。", vbCritical, "GM 控制台 · 启动失败"
  WScript.Quit 1
End If

' ---------- 2. 已在跑？问一句要不要换新代码 ----------
Dim health, ans, oldPids
health = HealthText(PORT)
If health <> "" Then
  oldPids = PidText(PORT)
  If oldPids = "" Then oldPids = "PID 未知"
  ans = MsgBox("8899 已有代理在运行（" & oldPids & "）。" & vbCrLf & vbCrLf & _
       "【是】停止它并启动新实例  —— 刚改过 proxy.py 就选这个" & vbCrLf & _
       "【否】不重启，只打开控制台页面" & vbCrLf & _
       "【取消】什么都不做", _
       vbYesNoCancel + vbQuestion, "GM 控制台 · 代理")
  If ans = vbCancel Then WScript.Quit 0
  If ans = vbNo Then
    WshShell.Run "http://127.0.0.1:" & PORT & "/", 1, False
    WScript.Quit 0
  End If
  If KillProxies(PORT) = 0 Then
    MsgBox "8899 有代理在响应，但没找到可结束的进程（可能不是本目录起的）。" & vbCrLf & vbCrLf & _
           "请双击「停止代理.vbs」查看详情，或到任务管理器结束 python.exe。", vbExclamation, "GM 控制台 · 代理"
    WScript.Quit 1
  End If
  If Not WaitPortFree(PORT, 6) Then
    MsgBox "旧代理已结束，但 6 秒内端口 8899 还在响应，可能有第二个实例。" & vbCrLf & vbCrLf & _
           "请再双击一次本文件，或先双击「停止代理.vbs」。", vbExclamation, "GM 控制台 · 代理"
    WScript.Quit 1
  End If
End If

' ---------- 3. 后台无窗口启动（日志由 proxy.py 自己写 proxy.log） ----------
' 用同目录的 pythonw.exe：没有控制台窗口，也不多一层 cmd 被连带收走
Dim runExe, pywExe, pyDir
runExe = pyExe
If InStr(pyExe, "\") > 0 Then
  pyDir = fso.GetParentFolderName(pyExe)
  pywExe = fso.BuildPath(pyDir, "pythonw.exe")
  If fso.FileExists(pywExe) Then runExe = pywExe
End If
WshShell.Run """" & runExe & """ """ & pyScript & """ --port " & PORT, 0, False

' ---------- 4. 等它起来（最多 6 秒），成功就直接开页面 ----------
Dim i, ok
ok = False
For i = 1 To 30
  WScript.Sleep 200
  If HealthText(PORT) <> "" Then
    ok = True
    Exit For
  End If
Next

If ok Then
  WshShell.Run "http://127.0.0.1:" & PORT & "/", 1, False
Else
  MsgBox "启动命令已发出，但 6 秒内没检测到 8899 响应。" & vbCrLf & vbCrLf & _
         "proxy.log 末尾：" & vbCrLf & LogTail(logFile, 800) & vbCrLf & vbCrLf & _
         "也可以双击「启动代理_带窗口.bat」看实时报错。", vbExclamation, "GM 控制台 · 启动失败"
End If

' ============================================================
' 工具函数
' ============================================================

' 探活：返回 /health 原文；没起来或不是本代理就返回空串
Function HealthText(port)
  Dim h, t
  t = ""
  On Error Resume Next
  Set h = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  h.setProxy 0
  h.setTimeouts 1200, 1200, 1200, 1200
  h.open "GET", "http://127.0.0.1:" & port & "/health", False
  h.send
  If Err.Number = 0 Then
    If h.Status = 200 Then
      If InStr(h.responseText, "gm-console-proxy") > 0 Then t = h.responseText
    End If
  End If
  On Error GoTo 0
  HealthText = t
End Function

' 等端口不再响应（旧进程退出后 socket 释放需要一点时间）
Function WaitPortFree(port, seconds)
  Dim k, limit
  limit = seconds * 10
  WaitPortFree = False
  For k = 1 To limit
    If HealthText(port) = "" Then
      WaitPortFree = True
      Exit For
    End If
    WScript.Sleep 100
  Next
End Function

' 当前跑 proxy.py 的 PID 列表（只用于显示，不杀）
Function PidText(port)
  Dim wmi, procs, p, cl, s
  s = ""
  On Error Resume Next
  Set wmi = GetObject("winmgmts:\\.\root\cimv2")
  On Error GoTo 0
  If IsObject(wmi) Then
    On Error Resume Next
    Set procs = wmi.ExecQuery("SELECT ProcessId,Name,CommandLine FROM Win32_Process WHERE Name='python.exe' OR Name='pythonw.exe'")
    On Error GoTo 0
    If IsObject(procs) Then
      On Error Resume Next
      For Each p In procs
        cl = LCase(p.CommandLine & "")
        If InStr(cl, "proxy.py") > 0 Then
          If InStr(cl, "--port") = 0 Or InStr(cl, "--port " & port) > 0 Then
            If s = "" Then
              s = "PID " & p.ProcessId
            Else
              s = s & ", " & p.ProcessId
            End If
          End If
        End If
      Next
      On Error GoTo 0
    End If
  End If
  PidText = s
End Function

' 结束跑 proxy.py 的 python 进程；返回成功结束的个数
Function KillProxies(port)
  Dim wmi, procs, p, cl, pid, rc
  KillProxies = 0
  On Error Resume Next
  Set wmi = GetObject("winmgmts:\\.\root\cimv2")
  On Error GoTo 0
  If IsObject(wmi) Then
    On Error Resume Next
    Set procs = wmi.ExecQuery("SELECT ProcessId,Name,CommandLine FROM Win32_Process WHERE Name='python.exe' OR Name='pythonw.exe'")
    On Error GoTo 0
    If IsObject(procs) Then
      On Error Resume Next
      For Each p In procs
        cl = LCase(p.CommandLine & "")
        If InStr(cl, "proxy.py") > 0 Then
          If InStr(cl, "--port") = 0 Or InStr(cl, "--port " & port) > 0 Then
            pid = p.ProcessId
            rc = WshShell.Run("taskkill /PID " & pid & " /F /T", 0, True)
            If rc = 0 Then KillProxies = KillProxies + 1
          End If
        End If
      Next
      On Error GoTo 0
    End If
  End If

  ' 兜底：WMI 不可用时解析 netstat，只结束 python 进程
  If KillProxies = 0 Then
    Dim ex, out, lines, i, parts, cand, name
    On Error Resume Next
    Set ex = WshShell.Exec("cmd /c netstat -ano -p tcp")
    out = ex.StdOut.ReadAll
    On Error GoTo 0
    lines = Split(out, vbCrLf)
    For i = 0 To UBound(lines)
      If InStr(lines(i), "LISTENING") > 0 And InStr(lines(i), ":" & port & " ") > 0 Then
        parts = Split(Trim(lines(i)), " ")
        cand = parts(UBound(parts))
        If IsNumeric(cand) And cand <> "0" Then
          name = ProcessName(cand)
          If LCase(Left(name, 6)) = "python" Then
            rc = WshShell.Run("taskkill /PID " & cand & " /F /T", 0, True)
            If rc = 0 Then KillProxies = KillProxies + 1
          End If
        End If
      End If
    Next
  End If
End Function

Function ProcessName(pid)
  Dim w2, q, r, n
  n = "?"
  On Error Resume Next
  Set w2 = GetObject("winmgmts:\\.\root\cimv2")
  Set q = w2.ExecQuery("SELECT Name FROM Win32_Process WHERE ProcessId=" & pid)
  For Each r In q
    n = r.Name
  Next
  On Error GoTo 0
  ProcessName = n
End Function

Function LogTail(path, n)
  Dim f, s
  LogTail = "(没有 proxy.log)"
  On Error Resume Next
  If fso.FileExists(path) Then
    Set f = fso.OpenTextFile(path, 1, False)
    s = f.ReadAll
    f.Close
    If Len(s) > n Then s = Right(s, n)
    If Trim(s) = "" Then s = "(日志为空)"
    LogTail = s
  End If
  On Error GoTo 0
End Function
