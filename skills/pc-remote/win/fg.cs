// fg.cs — 前台窗口小工具（pcctl / pcweb / guard.ps1 共用；编译成 %LOCALAPPDATA%\ClaudeHubFg\fg_<版本>.dll 缓存）
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.IO;
using System.Management;
using System.Threading;

public static class Fg {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int c);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint c);
    [DllImport("user32.dll")] static extern IntPtr GetTopWindow(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint f);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [StructLayout(LayoutKind.Sequential)] struct LII { public uint cb; public uint t; }
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII l);

    public static long Get() { return GetForegroundWindow().ToInt64(); }
    public static bool Alive(long h) { return h != 0 && IsWindow(new IntPtr(h)); }
    public static bool Visible(long h) { return h != 0 && IsWindowVisible(new IntPtr(h)); }
    public static string Title(long h) { var s = new StringBuilder(300); GetWindowText(new IntPtr(h), s, 300); return s.ToString(); }
    public static string Cls(long h) { var s = new StringBuilder(200); GetClassName(new IntPtr(h), s, 200); return s.ToString(); }
    public static uint Pid(long h) { uint p; GetWindowThreadProcessId(new IntPtr(h), out p); return p; }
    public static long Root(long h) { return GetAncestor(new IntPtr(h), 2).ToInt64(); }   // GA_ROOT

    // 用户（或注入的）最后一次键鼠输入距今的秒数
    public static double Idle() { var l = new LII(); l.cb = 8; GetLastInputInfo(ref l); return unchecked((uint)Environment.TickCount - l.t) / 1000.0; }

    // 系统时钟（毫秒，和 GetLastInputInfo 同一基准）、最后一次键鼠输入的时刻；用来判断“我们注入之后老板又动过没有”
    public static uint Tick() { return unchecked((uint)Environment.TickCount); }
    public static uint LastInput() { var l = new LII(); l.cb = 8; GetLastInputInfo(ref l); return l.t; }
    public static bool InputSince(uint mark, int slackMs) { return unchecked((int)(LastInput() - mark)) > slackMs; }

    // 把窗口压到最底层（不激活、不移动）
    public static bool Bottom(long h) { return SetWindowPos(new IntPtr(h), new IntPtr(1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010); }

    // 把焦点还给 h。先直接试；不行就挂到当前前台线程上再试（AttachThreadInput）；最后才用无害按键（F24 不绑定任何东西）取得“最后输入”资格
    public static bool Restore(long hv) {
        IntPtr h = new IntPtr(hv);
        if (hv == 0 || !IsWindow(h)) return false;
        if (GetForegroundWindow() == h) return true;
        if (IsIconic(h)) return false;                 // 用户自己最小化了的不去还原
        if (SetForegroundWindow(h) && GetForegroundWindow() == h) return true;
        uint p; uint ft = GetWindowThreadProcessId(GetForegroundWindow(), out p); uint me = GetCurrentThreadId();
        bool att = ft != 0 && ft != me && AttachThreadInput(me, ft, true);
        BringWindowToTop(h); SetForegroundWindow(h);
        if (att) AttachThreadInput(me, ft, false);
        if (GetForegroundWindow() == h) return true;
        keybd_event(0x87, 0, 0, UIntPtr.Zero); keybd_event(0x87, 0, 2, UIntPtr.Zero);   // VK_F24 按下/抬起
        SetForegroundWindow(h);
        return GetForegroundWindow() == h;
    }

    // 标题以 prefix 开头的可见顶层窗口（pcweb front 找标签所在的 Chrome 窗口）
    public static long FindByTitle(uint[] pids, string prefix) { foreach (var h in TopLevel(pids)) if (Title(h).StartsWith(prefix)) return h; return 0; }
    // 某些进程的可见顶层窗口（按 Z 序从上到下）
    public static long[] TopLevel(uint[] pids) {
        var set = new HashSet<uint>(pids); var r = new List<long>();
        IntPtr h = GetTopWindow(IntPtr.Zero); int n = 0;
        while (h != IntPtr.Zero && n++ < 5000) {
            if (IsWindowVisible(h)) { uint p; GetWindowThreadProcessId(h, out p); if (set.Contains(p)) r.Add(h.ToInt64()); }
            h = GetWindow(h, 2);   // GW_HWNDNEXT
        }
        return r.ToArray();
    }
}

// 前台守护（事件驱动，几乎不占 CPU）：guard.ps1 调 FgGuard.Run(目录)
// 1) 专用 Chrome（命令行含 ClaudeChrome 的 chrome.exe）新显示的窗口：前台不是它时压到最底层（显示时 + 0.6 秒后各一次）
// 2) 专用 Chrome 在最近 0.8 秒没有键鼠输入时自己跳到前台：焦点还给原来的窗口，并把它压到底层
// 3) 员工前台操作（episode.txt）到期且老板 1 秒没动：把焦点还给记下的窗口
public static class FgGuard {
    delegate void WinEventProc(IntPtr hook, uint ev, IntPtr hwnd, int idObj, int idChild, uint thread, uint time);
    delegate void TimerProc(IntPtr h, uint msg, IntPtr id, uint t);
    [DllImport("user32.dll")] static extern IntPtr SetWinEventHook(uint min, uint max, IntPtr mod, WinEventProc cb, uint pid, uint tid, uint flags);
    [DllImport("user32.dll")] static extern IntPtr SetTimer(IntPtr h, IntPtr id, uint ms, TimerProc cb);
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr h; public uint m; public IntPtr w; public IntPtr l; public uint t; public int x; public int y; }
    [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
    [DllImport("user32.dll")] static extern bool TranslateMessage(ref MSG m);
    [DllImport("user32.dll")] static extern IntPtr DispatchMessage(ref MSG m);
    [DllImport("user32.dll")] static extern void PostQuitMessage(int c);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint c);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);

    static WinEventProc evProc; static TimerProc tmProc;
    static string D, LogF;
    static HashSet<uint> cc = new HashSet<uint>(), notcc = new HashSet<uint>();
    static long prevFg, lastGood; static DateTime hbAt = DateTime.MinValue, pidAt = DateTime.MinValue;
    static List<KeyValuePair<long, DateTime>> pending = new List<KeyValuePair<long, DateTime>>();

    static void Log(string s) {
        try {
            var fi = new FileInfo(LogF); if (fi.Exists && fi.Length > 300 * 1024) { File.Copy(LogF, LogF + ".1", true); File.Delete(LogF); }
            File.AppendAllText(LogF, DateTime.Now.ToString("MM-dd HH:mm:ss") + " " + s + "\r\n", new UTF8Encoding(false));
        } catch { }
    }
    static string Desc(long h) { if (h == 0) return "无"; var t = Fg.Title(h); return t.Length > 40 ? t.Substring(0, 40) : t; }
    static bool IsCC(long h) {
        if (h == 0) return false; uint p = Fg.Pid(h); if (p == 0) return false;
        if (cc.Contains(p)) return true; if (notcc.Contains(p)) return false;
        bool yes = false;
        try {
            using (var q = new ManagementObjectSearcher("SELECT Name,CommandLine FROM Win32_Process WHERE ProcessId=" + p))
                foreach (ManagementObject o in q.Get()) { var n = (o["Name"] ?? "").ToString().ToLower(); var c = (o["CommandLine"] ?? "").ToString(); yes = n == "chrome.exe" && c.IndexOf("ClaudeChrome", StringComparison.OrdinalIgnoreCase) >= 0; }
        } catch { return false; }
        (yes ? cc : notcc).Add(p); return yes;
    }
    // 每次前台切换记一行到 focus.log（找“谁打断了老板”用）：时间、老板多久没动键鼠、员工前台操作/注入、从哪个窗口切到哪个窗口
    static string Proc(long h) { try { return System.Diagnostics.Process.GetProcessById((int)Fg.Pid(h)).ProcessName; } catch { return "?"; } }
    static void FocusLog(long from, long to) {
        try {
            string f = Path.Combine(D, "focus.log");
            var fi = new FileInfo(f); if (fi.Exists && fi.Length > 1024 * 1024) { File.Copy(f, f + ".1", true); File.Delete(f); }
            double idle = Fg.Idle();
            string ep = "", inj = "";
            try { var e = Path.Combine(D, "episode.txt"); if (File.Exists(e)) { var a = File.ReadAllText(e).Trim().Split('\t'); if (a.Length >= 3 && DateTimeOffset.UtcNow.ToUnixTimeSeconds() < long.Parse(a[2])) ep = a[0]; } } catch { }
            try { var m = Path.Combine(D, "inject.txt"); if (File.Exists(m)) { int ago = unchecked((int)(Fg.Tick() - uint.Parse(File.ReadAllText(m).Trim()))); if (ago >= 0 && ago < 5000) inj = (ago / 1000.0).ToString("0.0") + "s"; } } catch { }
            string kind = ep != "" ? "员工前台操作中(" + ep + ")" : IsCC(to) ? "专用Chrome" : idle >= 0.8 ? "无键鼠输入时被切(嫌疑)" : "有键鼠输入(老板切或打字时被切)";
            File.AppendAllText(f, DateTime.Now.ToString("MM-dd HH:mm:ss.f") + "\tidle=" + idle.ToString("0.0") + "\t" + kind + (inj != "" ? "\t注入" + inj + "前" : "\t") +
                "\t" + Proc(from) + "「" + Desc(from) + "」 → " + Proc(to) + "「" + Desc(to) + "」\r\n", new UTF8Encoding(false));
        } catch { }
    }
    static bool Off() { return File.Exists(Path.Combine(D, "guard.off")); }
    // pcweb front 调到前台给老板操作的窗口：allow.txt = "句柄<TAB>到期unix秒"，到期前不压、不抢回
    static bool Allowed(long h) {
        try { var f = Path.Combine(D, "allow.txt"); if (!File.Exists(f)) return false; var a = File.ReadAllText(f).Trim().Split('\t');
              return a.Length >= 2 && long.Parse(a[0]) == h && DateTimeOffset.UtcNow.ToUnixTimeSeconds() < long.Parse(a[1]); } catch { return false; }
    }

    static void OnEvent(IntPtr hook, uint ev, IntPtr hwnd, int idObj, int idChild, uint thread, uint time) {
        try {
            if (Off()) return;
            long h = hwnd.ToInt64();
            if (ev == 3) {   // EVENT_SYSTEM_FOREGROUND
                long fg = Fg.Get(); if (fg == 0) return;
                if (fg != prevFg) FocusLog(prevFg, fg);
                if (File.Exists(Path.Combine(D, "guard.debug"))) Log("[调试] 前台 " + Desc(prevFg) + " → " + Desc(fg) + " cc=" + IsCC(fg) + "/" + IsCC(prevFg) + " idle=" + Fg.Idle().ToString("0.0"));
                if (fg != prevFg && IsCC(fg) && !Allowed(fg) && prevFg != 0 && !IsCC(prevFg) && Fg.Idle() >= 0.8) {
                    long back = Fg.Alive(prevFg) ? prevFg : lastGood;
                    bool ok = Fg.Restore(back); Fg.Bottom(fg);
                    Log("专用 Chrome 窗口「" + Desc(fg) + "」自己跳到前台（没人点它），已还给「" + Desc(back) + "」=" + ok + " 并压到底层");
                    fg = Fg.Get();
                }
                prevFg = fg; if (!IsCC(fg)) lastGood = fg;
            } else if (ev == 0x8002 && idObj == 0 && idChild == 0) {   // EVENT_OBJECT_SHOW 窗口本身
                if (Fg.Root(h) != h) return;
                if (GetWindow(hwnd, 4) != IntPtr.Zero) return;            // 有 owner 的（菜单、对话框）不管
                if ((GetWindowLong(hwnd, -20) & 0x80) != 0) return;       // WS_EX_TOOLWINDOW（提示框等）不管
                if (!Fg.Cls(h).StartsWith("Chrome_WidgetWin_")) return;
                if (!IsCC(h) || Allowed(h)) return;
                long fg = Fg.Get(); if (IsCC(fg)) return;                 // 有人正在专用 Chrome 里操作：不管
                Fg.Bottom(h); pending.Add(new KeyValuePair<long, DateTime>(h, DateTime.Now.AddMilliseconds(600)));
                Log("专用 Chrome 新窗口「" + Desc(h) + "」压到底层（前台是「" + Desc(fg) + "」）");
            }
        } catch (Exception e) { Log("错误 " + e.Message); }
    }

    static void OnTimer(IntPtr hw, uint msg, IntPtr id, uint t) {
        try {
            var now = DateTime.Now;
            if (File.Exists(Path.Combine(D, "guard.restart"))) { try { File.Delete(Path.Combine(D, "guard.restart")); } catch { } Log("脚本更新，退出（马上由新版接替）"); PostQuitMessage(0); return; }
            if ((now - hbAt).TotalSeconds >= 5) { File.WriteAllText(Path.Combine(D, "guard.hb"), System.Diagnostics.Process.GetCurrentProcess().Id.ToString()); hbAt = now; }
            if ((now - pidAt).TotalMinutes >= 10) { cc.Clear(); notcc.Clear(); pidAt = now; }   // 进程号可能被复用，定期重认
            if (Off()) { pending.Clear(); return; }
            for (int i = pending.Count - 1; i >= 0; i--) if (pending[i].Value <= now) { long h = pending[i].Key; pending.RemoveAt(i); if (Fg.Alive(h) && !IsCC(Fg.Get()) && !Allowed(h)) Fg.Bottom(h); }
            string ep = Path.Combine(D, "episode.txt");
            if (File.Exists(ep)) {
                var a = File.ReadAllText(ep).Trim().Split('\t');
                if (a.Length >= 3) {
                    long prev = long.Parse(a[1]), until = long.Parse(a[2]);
                    if (DateTimeOffset.UtcNow.ToUnixTimeSeconds() >= until && Fg.Idle() >= 1) {
                        string m = "";
                        if (Fg.Alive(prev) && Fg.Get() != prev) m = Fg.Restore(prev) ? "已把焦点还给「" + Desc(prev) + "」" : "没能把焦点还给「" + Desc(prev) + "」";
                        File.Delete(ep);
                        if (m != "") Log("会话 " + a[0] + " 的前台操作结束，" + m);
                    }
                } else File.Delete(ep);
            }
        } catch (Exception e) { Log("错误 " + e.Message); }
    }

    public static void Run(string dir) {
        D = dir; LogF = Path.Combine(D, "guard.log");
        Log("启动 pid=" + System.Diagnostics.Process.GetCurrentProcess().Id);
        prevFg = Fg.Get(); lastGood = IsCC(prevFg) ? 0 : prevFg; pidAt = DateTime.Now;
        // 启动时：前台不是专用 Chrome 的话，把它已经挡在上面的窗口都压到底层
        try {
            if (!IsCC(prevFg)) {
                var ids = new List<uint>();
                using (var q = new ManagementObjectSearcher("SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='chrome.exe'"))
                    foreach (ManagementObject o in q.Get()) if ((o["CommandLine"] ?? "").ToString().IndexOf("ClaudeChrome", StringComparison.OrdinalIgnoreCase) >= 0) { ids.Add((uint)o["ProcessId"]); cc.Add((uint)o["ProcessId"]); }
                int n = 0; foreach (var h in Fg.TopLevel(ids.ToArray())) if (Fg.Cls(h).StartsWith("Chrome_WidgetWin_") && Fg.Title(h) != "") { Fg.Bottom(h); n++; }
                if (n > 0) Log("启动时把专用 Chrome 的 " + n + " 个窗口压到底层");
            }
        } catch (Exception e) { Log("错误 " + e.Message); }
        evProc = OnEvent; tmProc = OnTimer;
        SetWinEventHook(3, 3, IntPtr.Zero, evProc, 0, 0, 2);            // WINEVENT_SKIPOWNPROCESS
        SetWinEventHook(0x8002, 0x8002, IntPtr.Zero, evProc, 0, 0, 2);
        SetTimer(IntPtr.Zero, IntPtr.Zero, 500, tmProc);
        MSG msg; while (GetMessage(out msg, IntPtr.Zero, 0, 0) > 0) { TranslateMessage(ref msg); DispatchMessage(ref msg); }
        Log("退出");
    }
}
