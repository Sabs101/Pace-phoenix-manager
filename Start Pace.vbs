' Double-click to start Pace. It opens in your browser; no window stays open.
Option Explicit
Dim shell, files, folder, python
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder

python = ""
If Works("py -3") Then
  python = "py -3"
ElseIf Works("python") Then
  python = "python"
End If

If python = "" Then
  If MsgBox("Pace needs Python, a free program this computer doesn't have yet." & vbCrLf & vbCrLf & _
            "Open the download page? On the first screen of the installer, tick ""Add python.exe to PATH"". " & _
            "Then double-click Start Pace again.", vbYesNo + vbInformation, "Set up Pace") = vbYes Then
    shell.Run "https://www.python.org/downloads/"
  End If
  WScript.Quit
End If

shell.Run python & " """ & folder & "\pace.py""", 0, False

Function Works(command)
  On Error Resume Next
  Works = (shell.Run("cmd /c " & command & " -c ""import sys; sys.exit(sys.version_info < (3, 10))""", 0, True) = 0)
  If Err.Number <> 0 Then Works = False
End Function
