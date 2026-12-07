' Start guard.ps1 without a window (called by EnsureGuard in fglib.ps1)
Set sh = CreateObject("WScript.Shell")
d = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\ClaudeHubFg"
sh.Run "powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & d & "\guard.ps1""", 0, False
