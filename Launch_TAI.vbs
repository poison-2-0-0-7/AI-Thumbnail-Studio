' TAI Desktop Silent Launcher (Zero Console / Double-Click)
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
ScriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = ScriptDir
Set ProcEnv = WshShell.Environment("Process")
If Len(ProcEnv("PYTHONPATH")) > 0 Then
    ProcEnv("PYTHONPATH") = ScriptDir & ";" & ProcEnv("PYTHONPATH")
Else
    ProcEnv("PYTHONPATH") = ScriptDir
End If

' Run desktop launcher via pythonw.exe completely hidden (style 0 = hidden, wait = False)
WshShell.Run "pythonw.exe -m modules.control_center.desktop_launcher", 0, False
