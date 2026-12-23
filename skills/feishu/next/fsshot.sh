#!/bin/zsh
# fsshot.sh 名字 — 截飞书主窗口小图（PrintWindow，不抢前台），拉回 ~/work/houqin-fg/fsnext/shots/名字.png
n=${1:-shot}; mkdir -p ~/work/houqin-fg/fsnext/shots
tsx sh mac --timeout 60 <<PS >/dev/null
Add-Type -AssemblyName System.Drawing
if (-not ('FsP' -as [type])) { Add-Type -ReferencedAssemblies System.Drawing @"
using System; using System.Runtime.InteropServices; using System.Drawing;
public class FsP { [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
  [StructLayout(LayoutKind.Sequential)] public struct R { public int l, t, r, b; }
  [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out R r);
  public static Bitmap Cap(IntPtr h) { R r; GetWindowRect(h, out r); var b = new Bitmap(r.r - r.l, r.b - r.t); using (var g = Graphics.FromImage(b)) { var dc = g.GetHdc(); PrintWindow(h, dc, 2); g.ReleaseHdc(dc); } return b; } }
"@ }
\$p = @(Get-Process Feishu -ErrorAction SilentlyContinue | ? { \$_.MainWindowHandle -ne 0 -and \$_.MainWindowTitle -match '^(飞书|Feishu|Lark)\$' })[0]
\$b = [FsP]::Cap(\$p.MainWindowHandle); \$w = 900; \$h = [int](\$b.Height * \$w / \$b.Width)
\$s = New-Object Drawing.Bitmap \$b, \$w, \$h; \$s.Save("\$env:TEMP\\fsshot.png", [Drawing.Imaging.ImageFormat]::Png)
PS
tsx pull mac '~/AppData/Local/Temp/fsshot.png' -d /tmp/fsshot_dl >/dev/null 2>&1
f=$(ls -t /tmp/fsshot_dl/fsshot*.png 2>/dev/null | head -1); [ -n "$f" ] && mv "$f" ~/work/houqin-fg/fsnext/shots/$n.png && echo ~/work/houqin-fg/fsnext/shots/$n.png
