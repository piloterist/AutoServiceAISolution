' ESP Send: starts espsend.ps1 without a console window. Argument: the espsend:// link.
Option Explicit
Dim shell, fso, folder, link
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
folder = fso.GetParentFolderName(WScript.ScriptFullName)
link = ""
If WScript.Arguments.Count > 0 Then link = Replace(WScript.Arguments(0), """", "")
shell.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & folder & "\espsend.ps1"" """ & link & """", 0, False
