' ============================================================
' GM 控制台 · 停止本地代理
' 双击结束占用 8899 的 proxy.py 进程。
' 优先用 WMI 按命令行精确匹配（只杀跑 proxy.py 的 python/pythonw），不误杀其它 python。
' 找不到时退回解析 netstat；端口被非 python 程序占用则只提示、不强杀。
' ============================================================
Option Explicit

Dim fso, WshShell, PORT
Dim wmi, procs, p, cl, pid, rc, msg
Dim killed, found, skipped
Dim out, lines, i, line, parts, cand, plist, arr, j, pname

Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
PORT = 8899
killed = 0
found = 0
skipped = ""

' ---------- 1) WMI 精确匹配：python/pythonw 且命令行含 proxy.py ----------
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
        ' 端口匹配：没写 --port（默认 8899），或显式 --port 8899
        If InStr(cl, "--port") = 0 Or InStr(cl, "--port " & PORT) > 0 Then
          pid = p.ProcessId
          found = found + 1
          rc = WshShell.Run("taskkill /PID " & pid & " /F /T", 0, True)
          If rc = 0 Then
            killed = killed + 1
          Else
            skipped = skipped & vbCrLf & "  PID " & pid & "（taskkill 返回 " & rc & "）"
          End If
        End If
      End If
    Next
    On Error GoTo 0
  End If
End If

' ---------- 2) 兜底：解析 netstat 找 8899 监听者（VBS 内解析，不用管道） ----------
If found = 0 Then
  plist = ""
  On Error Resume Next
  Set procs = WshShell.Exec("cmd /c netstat -ano -p tcp")
  out = procs.StdOut.ReadAll
  On Error GoTo 0
  lines = Split(out, vbCrLf)
  For i = 0 To UBound(lines)
    line = lines(i)
    If InStr(line, "LISTENING") > 0 And InStr(line, ":" & PORT & " ") > 0 Then
      parts = Split(Trim(line), " ")
      cand = parts(UBound(parts))
      If IsNumeric(cand) And cand <> "0" Then
        If InStr("," & plist & ",", "," & cand & ",") = 0 Then
          If plist = "" Then
            plist = cand
          Else
            plist = plist & "," & cand
          End If
        End If
      End If
    End If
  Next
  If plist <> "" Then
    arr = Split(plist, ",")
    For j = 0 To UBound(arr)
      pname = ProcessName(arr(j))
      If LCase(Left(pname, 6)) = "python" Then
        found = found + 1
        rc = WshShell.Run("taskkill /PID " & arr(j) & " /F /T", 0, True)
        If rc = 0 Then
          killed = killed + 1
        Else
          skipped = skipped & vbCrLf & "  PID " & arr(j) & "（taskkill 返回 " & rc & "）"
        End If
      Else
        skipped = skipped & vbCrLf & "  PID " & arr(j) & " 被 " & pname & " 占用，未结束"
      End If
    Next
  End If
End If

' ---------- 3) 汇报 ----------
If killed > 0 Then
  WScript.Sleep 500
  msg = "已停止本地代理（结束 " & killed & " 个进程）。"
  If PortListening(PORT) Then
    msg = msg & vbCrLf & vbCrLf & "注意：端口 " & PORT & " 仍在监听，可能有第二个实例，请再双击一次本脚本。"
  Else
    msg = msg & vbCrLf & vbCrLf & "端口 " & PORT & " 已释放。"
  End If
  If skipped <> "" Then msg = msg & vbCrLf & "未结束：" & skipped
  MsgBox msg, vbInformation, "GM 控制台 · 代理"
ElseIf found > 0 Then
  MsgBox "找到了代理进程，但没能结束：" & skipped & vbCrLf & vbCrLf & "可尝试右键以管理员身份运行本脚本，或到任务管理器结束 python.exe。", vbExclamation, "GM 控制台 · 代理"
ElseIf skipped <> "" Then
  MsgBox "端口 " & PORT & " 被其它程序占用，已跳过（不会强杀非 python 进程）：" & skipped, vbExclamation, "GM 控制台 · 代理"
Else
  MsgBox "没有找到正在监听 " & PORT & " 的代理进程。" & vbCrLf & vbCrLf & "代理可能已经停了。启动方式：双击「启动代理.vbs」或「启动代理.cmd」。", vbInformation, "GM 控制台 · 代理"
End If

' ---------- 工具函数 ----------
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

Function PortListening(port)
  Dim e, o, ls, k
  PortListening = False
  On Error Resume Next
  Set e = WshShell.Exec("cmd /c netstat -ano -p tcp")
  o = e.StdOut.ReadAll
  On Error GoTo 0
  ls = Split(o, vbCrLf)
  For k = 0 To UBound(ls)
    If InStr(ls(k), "LISTENING") > 0 And InStr(ls(k), ":" & port & " ") > 0 Then
      PortListening = True
    End If
  Next
End Function
