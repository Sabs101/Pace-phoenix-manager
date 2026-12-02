Set WshShell = CreateObject("WScript.Shell")
Set objFSO = CreateObject("Scripting.FileSystemObject")
strFolder = objFSO.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = strFolder
WshShell.Run "python " & Chr(34) & strFolder & "\app.py" & Chr(34) & " --pace-launch", 0, False
