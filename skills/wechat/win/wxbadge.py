# -*- coding: utf-8 -*-
"""wxbadge — 双开时给副号（2 号）微信窗口顶上贴一条橙色“副号”标签（12-23）。pythonw 常驻，单实例。
标签是本进程自己的小窗口：点不到、不抢焦点、不挂到微信窗口上，只跟着副号窗口移动，并且只压在它上面一层（别的窗口盖住微信时也盖住标签）。
副号最小化、关到托盘或没登录时标签隐藏。主号窗口不动。停止：python wxbadge.py stop"""
import sys, os, time, ctypes
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import win32gui, win32con, win32api, win32event, winerror
import wxacct

CLS = 'ClaudeWxBadge'
TEXT = '副号 · 不是主号'
OFF = os.path.join(HERE, 'badge.off')
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


def main_window(pid):
    """副号主窗口：同进程、可见、标题“微信”、面积最大的一个（登录窗口也算）。"""
    import win32process
    best = (0, 0)
    def cb(h, _):
        nonlocal best
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] == pid \
                and win32gui.GetWindowText(h) in ('微信', 'Weixin', 'WeChat') and win32gui.GetClassName(h).startswith(('Qt', 'mmui')) \
                and 'ToolSaveBits' not in win32gui.GetClassName(h):
            l, t, r, b = win32gui.GetWindowRect(h)
            best = max(best, ((r - l) * (b - t), h))
        return True
    win32gui.EnumWindows(cb, None)
    return best[1]


def paint(hwnd, msg, wp, lp):
    if msg == win32con.WM_PAINT:
        dc, ps = win32gui.BeginPaint(hwnd)
        rc = win32gui.GetClientRect(hwnd)
        br = win32gui.CreateSolidBrush(win32api.RGB(230, 110, 0)); win32gui.FillRect(dc, rc, br); win32gui.DeleteObject(br)
        lf = win32gui.LOGFONT(); lf.lfHeight = -int(rc[3] * 0.62); lf.lfWeight = 700; lf.lfFaceName = 'Microsoft YaHei UI'
        f = win32gui.CreateFontIndirect(lf); old = win32gui.SelectObject(dc, f)
        win32gui.SetBkMode(dc, win32con.TRANSPARENT); win32gui.SetTextColor(dc, win32api.RGB(255, 255, 255))
        win32gui.DrawText(dc, TEXT, -1, rc, win32con.DT_CENTER | win32con.DT_VCENTER | win32con.DT_SINGLELINE)
        win32gui.SelectObject(dc, old); win32gui.DeleteObject(f); win32gui.EndPaint(hwnd, ps)
        return 0
    if msg == win32con.WM_CLOSE:
        win32gui.DestroyWindow(hwnd); return 0
    if msg == win32con.WM_DESTROY:
        os._exit(0)
    return win32gui.DefWindowProc(hwnd, msg, wp, lp)


def run():
    if os.path.exists(OFF):          # 老板 / 员工用 wx badge off 关掉过：不自动出现
        return
    m = win32event.CreateMutex(None, False, 'ClaudeWxBadge_Mutex')
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        return
    wc = win32gui.WNDCLASS(); wc.lpszClassName = CLS; wc.lpfnWndProc = paint; wc.hInstance = win32api.GetModuleHandle(None)
    win32gui.RegisterClass(wc)
    ex = win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | 0x08000000   # NOACTIVATE
    w = win32gui.CreateWindowEx(ex, CLS, 'claude-wx-badge', win32con.WS_POPUP, 0, 0, 10, 10, 0, 0, wc.hInstance, None)
    win32gui.SetLayeredWindowAttributes(w, 0, 235, win32con.LWA_ALPHA)
    last = None; shown = False; tgt = 0; find_at = 0
    while True:
        win32gui.PumpWaitingMessages()
        now = time.time()
        if now >= find_at or (tgt and not win32gui.IsWindow(tgt)):
            pid = wxacct.acct_pid('2'); tgt = main_window(pid) if pid else 0
            find_at = now + (2 if pid else 15)
        vis = bool(tgt) and win32gui.IsWindow(tgt) and win32gui.IsWindowVisible(tgt) and not win32gui.IsIconic(tgt)
        if vis:
            l, t, r, b = win32gui.GetWindowRect(tgt)
            s = (ctypes.windll.user32.GetDpiForWindow(tgt) or 96) / 96.0
            bw, bh = int(150 * s), int(22 * s)
            pos = (l + (r - l - bw) // 2, t + int(3 * s), bw, bh)
            above = win32gui.GetWindow(tgt, win32con.GW_HWNDPREV)
            if pos != last or above != w or not shown:
                win32gui.SetWindowPos(w, above if above and above != w else win32con.HWND_TOP, *pos, win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
                last, shown = pos, True
        elif shown:
            win32gui.ShowWindow(w, win32con.SW_HIDE); shown = False; last = None
        time.sleep(0.12 if vis else 1.0)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'on' and os.path.exists(OFF):
        os.remove(OFF)
    if len(sys.argv) > 1 and sys.argv[1] == 'stop':
        open(OFF, 'w').close()
        h = win32gui.FindWindow(CLS, None)
        if h:
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
        print('stopped' if h else 'not running')
    else:
        run()
