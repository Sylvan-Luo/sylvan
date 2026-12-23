# -*- coding: utf-8 -*-
"""wxagent — 微信 4.x（Weixin.exe）截图 + OCR 自动化，运行在用户的 Windows 电脑上。

用法（一般由 mini 上的 ~/tools/wechat/wx 调用，不用手敲）：
  python wxagent.py scan                 读一次会话列表，打印 JSON
  python wxagent.py loop [秒=4]          常驻：每隔几秒 scan，发现私聊新消息写进 feed.json
  python wxagent.py send <名字b64> <内容b64> [--dry]   给私聊好友发一条消息（群聊默认拒绝；--group-ok 由 wx 在白名单群时传入）
  python wxagent.py read <名字b64>       打开某个私聊，读出可见的最近消息（会把它标成已读）
  python wxagent.py shot                 把微信窗口截图存成 shot.png

只用截图（PrintWindow）和 Windows 自带中文 OCR，不注入、不读数据库、不改微信文件。
"""
import sys, os, json, time, re, base64, traceback, hashlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wxlib as L
import win32gui, win32con, win32api

FEED = os.path.join(HERE, 'feed.json')
CONF = os.path.join(HERE, 'config.json')
LOG = os.path.join(HERE, 'agent.log')

# 永远当作“不是私聊好友”的会话名（服务号、折叠群等）
NOT_PRIVATE = {'公众号', '服务号', '订阅号', '订阅号消息', '服务通知', '微信团队', '微信支付', '文件传输助手',
               '折叠的群聊', '群聊', '腾讯新闻', '微信运动', 'QQ邮箱提醒', '腾讯视频', '微信游戏', '视频号',
               '小程序客服消息', '朋友推荐消息', '新的朋友', '漂流瓶', '附近的人', '语音记事本', '微信收款助手',
               '微信卡包', '公众号消息', '看一看', '搜一搜'}


def log(*a):
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%m-%d %H:%M:%S ') + ' '.join(str(x) for x in a) + '\n')
    except Exception:
        pass


def load_conf():
    try:
        with open(CONF, encoding='utf-8') as f:
            c = json.load(f)
    except Exception:
        c = {}
    c.setdefault('groups', [])        # 手动指定为群聊（识别不出来时用）
    c.setdefault('private', [])       # 手动指定为私聊
    c.setdefault('ignore', [])        # 不提醒
    return c


# ---------------------------------------------------------------- 版面
class Layout:
    def __init__(self, img, s):
        self.img = img
        self.a = np.asarray(img).astype(np.int16)
        self.s = s
        H, W = self.a.shape[:2]
        y = int(H * 0.55)
        row = self.a[y]
        x = int(30 * s)
        # 左侧导航栏 → 会话列表：颜色跳变
        self.list_left = None
        for i in range(x, min(W - 1, int(140 * s))):
            if np.abs(row[i + 1] - row[i]).max() >= 6 and np.abs(row[i + 2] - row[i]).max() >= 6:
                self.list_left = i + 1
                break
        if self.list_left is None:
            self.list_left = int(67 * s)
        # 会话列表 → 聊天区：遇到接近纯白（≥245）且持续
        self.list_right = None
        for i in range(self.list_left + int(120 * s), min(W - 3, self.list_left + int(420 * s))):
            if row[i].min() >= 245 and row[i + 2].min() >= 245 and row[i - 1].min() < 245:
                self.list_right = i
                break
        if self.list_right is None:
            self.list_right = self.list_left + int(161 * s)
        self.H, self.W = H, W

    def compact(self):
        """窗口太窄时微信收起会话列表（只剩聊天，左上角有“<”）：导航栏右边直接是接近纯白的聊天区。"""
        y = int(self.H * 0.55)
        c = self.a[y, self.list_left + int(6 * self.s)]
        return bool(c.min() >= 246) or (self.list_right - self.list_left) > 300 * self.s

    def blank(self):
        """主窗口被关到托盘时，Qt 内容是一整片白。"""
        return float(self.a.std()) < 12


def widen(h, s):
    """窄屏模式时把窗口拉宽到 600 逻辑像素（不激活、不改 Z 顺序；用户同意过）。"""
    l, t, r, b = win32gui.GetWindowRect(h)
    want = int(600 * s)
    if r - l >= want:
        want = r - l + int(120 * s)
    mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(h, 2))['Work']
    nl = l if os.path.exists(HIDDEN) else max(mon[0], min(l, mon[2] - want))
    win32gui.SetWindowPos(h, 0, nl, t, want, b - t, 0x0004 | 0x0010)   # SWP_NOZORDER | SWP_NOACTIVATE
    time.sleep(0.8)
    log('widen', l, t, r, b, '->', nl, want)


def fit_on_show(h):
    """把要显示给用户的窗口压到舒服的大小：不超过 config 的 show_w/show_h（逻辑像素，默认 980×700），
    保留左上角、夹进工作区。**只缩不放**——用户自己拉小的窗口不动，只把（托盘读列表时被拉到满屏高的）大窗口收回来。"""
    try:
        conf = load_conf()
        s = L.dpi_scale(h)
        l, t, r, b = win32gui.GetWindowRect(h)
        mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(h, 2))['Work']
        maxw = min(int(conf.get('show_w', 980) * s), mon[2] - mon[0])
        maxh = min(int(conf.get('show_h', 700) * s), mon[3] - mon[1])
        w = min(r - l, maxw)
        hgt = min(b - t, maxh)
        if w >= r - l and hgt >= b - t:
            return False                      # 已经够小，不动
        nl = max(mon[0], min(l, mon[2] - w))
        nt = max(mon[1], min(t, mon[3] - hgt))
        win32gui.SetWindowPos(h, 0, nl, nt, w, hgt, 0x0004)   # SWP_NOZORDER
        time.sleep(0.2)
        log('fit_on_show', r - l, b - t, '->', w, hgt)
        return True
    except Exception:
        log('fit_on_show error', traceback.format_exc())
        return False


def _tray_rect():
    """微信托盘图标的位置（Shell_NotifyIconGetRect，uID=0）。图标被收进“^”时返回的是“^”的位置。"""
    import ctypes
    from ctypes import wintypes

    class NII(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('hWnd', wintypes.HWND), ('uID', wintypes.UINT), ('guidItem', ctypes.c_byte * 16)]
    import win32process, wxacct
    want = wxacct.window_pid(); tray = 0; w = 0
    while want:                             # 双开时每个微信各有一个托盘窗口：只要当前号那个进程的
        w = win32gui.FindWindowEx(0, w, None, 'WxTrayIconMessageWindow')
        if not w:
            break
        if win32process.GetWindowThreadProcessId(w)[1] == want:
            tray = w; break
    if not tray:
        return None
    for uid in (0, 1):
        n = NII(); n.cbSize = ctypes.sizeof(NII); n.hWnd = tray; n.uID = uid
        r = wintypes.RECT()
        if ctypes.windll.shell32.Shell_NotifyIconGetRect(ctypes.byref(n), ctypes.byref(r)) == 0:
            return (r.left, r.top, r.right, r.bottom)
    return None


def _chevron_rect():
    try:
        import uiautomation as auto
        auto.SetGlobalSearchTimeout(1.5)
        tb = auto.PaneControl(searchDepth=1, ClassName='Shell_TrayWnd')
        b = tb.ButtonControl(AutomationId='SystemTrayIcon', Name='显示隐藏的图标')
        if b.Exists(0.5):
            r = b.BoundingRectangle
            return (r.left, r.top, r.right, r.bottom)
    except Exception:
        pass
    return None


def idle_seconds():
    import ctypes
    from ctypes import wintypes

    class LII(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]
    li = LII(); li.cbSize = ctypes.sizeof(LII)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


def unminimize_quietly(h):
    """最小化的窗口（最小化时读不到）：先挪到屏幕外，再不激活地还原——用户看来还是最小化着，任务栏按钮保留；
    用户点任务栏按钮时，watch_user_open 会把它挪回原位置。"""
    pl = win32gui.GetWindowPlacement(h)   # (flags, showCmd, ptMin, ptMax, rcNormal)
    l, t, r, b = pl[4]
    vx = win32api.GetSystemMetrics(76)
    with open(HIDDEN, 'w') as f:
        json.dump({'rect': [l, t, r, b], 'ts': time.time(), 'keep_tab': True, 'from': 'minimized'}, f)
    off = vx - (r - l) - 2000
    # 仍保持最小化、只把“还原后的位置”改到屏幕外；再不激活地还原。Windows 可能把它贴回屏幕内，所以紧接着再挪一次
    win32gui.SetWindowPlacement(h, (pl[0], 7, pl[2], pl[3], (off, t, off + (r - l), b)))   # SW_SHOWMINNOACTIVE
    win32gui.ShowWindow(h, 4)                                                             # SW_SHOWNOACTIVATE
    win32gui.SetWindowPos(h, 1, off, t, r - l, b - t, 0x0010)                             # HWND_BOTTOM, NOACTIVATE
    time.sleep(0.6)
    log('unminimize quietly', not win32gui.IsIconic(h))
    return not win32gui.IsIconic(h)


def reopen_from_tray(h, to_back=True):
    """主窗口被关到托盘（内容空白）时，像用户一样点右下角托盘里的微信图标把它打开，
    然后把焦点还给原来的窗口、把微信放到最底层（不挡东西，后台照样能读）。返回 True/False。"""
    prev = win32gui.GetForegroundWindow()
    if np.asarray(L.capture(h)).std() >= 12:
        return True                      # 用户刚自己打开了，不动
    r = _tray_rect()
    if not r:
        log('reopen: 找不到托盘图标')
        return False
    chev = _chevron_rect()
    if chev and abs(r[0] - chev[0]) < 4 and abs(r[1] - chev[1]) < 4:
        # 图标在“显示隐藏的图标”里：先点开“^”
        L.click((chev[0] + chev[2]) / 2, (chev[1] + chev[3]) / 2)
        time.sleep(0.8)
        r = _tray_rect()
        if not r or (abs(r[0] - chev[0]) < 4 and abs(r[1] - chev[1]) < 4):
            L.key(win32con.VK_ESCAPE)
            log('reopen: 溢出面板里没找到微信图标')
            return False
    L.click((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
    ok = False
    for _ in range(20):
        time.sleep(0.25)
        if np.asarray(L.capture(h)).std() >= 12:
            ok = True
            break
    if to_back:
        if prev and prev != h:
            restore_fg(prev)
        try:
            if load_conf().get('tray_mode', True):
                hide_offscreen(h)          # 用户关到托盘的本意是“别显示”：挪到屏幕外，看起来还在托盘里
            else:
                win32gui.SetWindowPos(h, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)   # HWND_BOTTOM
        except Exception:
            log('hide error', traceback.format_exc())
    elif ok:
        fit_on_show(h)          # 留在屏幕上给用户/操作用时，压到舒服大小
    log('reopen from tray', ok)
    return ok


# ---------------------------------------------------------------- 托盘模式（窗口挪到屏幕外）
import wxacct
SFX = '' if wxacct.ACCT == '1' else '_' + wxacct.ACCT      # 副号的托盘记录、截图单独存
HIDDEN = os.path.join(HERE, 'hidden%s.json' % SFX)


def _taskbar(h, add):
    """去掉 / 加回任务栏按钮（ITaskbarList）。"""
    try:
        import comtypes, comtypes.client
        from comtypes import GUID, COMMETHOD, HRESULT
        from ctypes import c_void_p

        class ITaskbarList(comtypes.IUnknown):
            _iid_ = GUID('{56FDF342-FD6D-11d0-958A-006097C9A090}')
            _methods_ = [COMMETHOD([], HRESULT, 'HrInit'),
                         COMMETHOD([], HRESULT, 'AddTab', (['in'], c_void_p, 'hwnd')),
                         COMMETHOD([], HRESULT, 'DeleteTab', (['in'], c_void_p, 'hwnd')),
                         COMMETHOD([], HRESULT, 'ActivateTab', (['in'], c_void_p, 'hwnd')),
                         COMMETHOD([], HRESULT, 'SetActiveAlt', (['in'], c_void_p, 'hwnd'))]
        comtypes.CoInitialize()
        tb = comtypes.client.CreateObject(GUID('{56FDF344-FD6D-11d0-958A-006097C9A090}'), interface=ITaskbarList)
        tb.HrInit()
        (tb.AddTab if add else tb.DeleteTab)(h)
    except Exception:
        log('taskbar error', traceback.format_exc())


def is_hidden(h):
    return os.path.exists(HIDDEN)


def hide_offscreen(h, keep_tab=False):
    """托盘模式：窗口保持打开（微信照常绘制，能读），但挪到所有屏幕外面、去掉任务栏按钮（最小化来的保留按钮）。"""
    l, t, r, b = win32gui.GetWindowRect(h)
    vx = win32api.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    if l < vx - 100:
        return
    if win32gui.GetForegroundWindow() == h:
        log('hide skipped: 微信在前台（用户在用）')
        return
    if fit_on_show(h):                 # 收进托盘前先把尺寸压到正常（不在前台，用户看不到），记录的“原大小”就不会是满屏
        l, t, r, b = win32gui.GetWindowRect(h)
    with open(HIDDEN, 'w') as f:
        json.dump({'rect': [l, t, r, b], 'ts': time.time(), 'keep_tab': keep_tab}, f)
    win32gui.SetWindowPos(h, 1, vx - (r - l) - 2000, t, 0, 0, 0x0001 | 0x0010)   # HWND_BOTTOM, NOSIZE, NOACTIVATE
    if not keep_tab:
        _taskbar(h, False)
    log('hide offscreen', l, t, r, b)


def unhide(h, activate=False):
    """挪回原来的位置、加回任务栏按钮。"""
    try:
        with open(HIDDEN) as f:
            l, t, r, b = json.load(f)['rect']
    except Exception:
        return False
    try:
        os.remove(HIDDEN)
    except Exception:
        pass
    win32gui.SetWindowPos(h, 0, l, t, r - l, b - t, 0x0004 | (0 if activate else 0x0010))   # 原位置、原大小
    _taskbar(h, True)
    if activate:
        fit_on_show(h)          # 显示给用户时压到舒服大小，别占满屏
        L.activate(h)
    log('unhide', l, t, r, b)
    return True


def watch_user_open(stop):
    """托盘模式下，用户点托盘图标（微信变成前台）时，立刻把窗口挪回来。"""
    import win32process
    while not stop.is_set():
        try:
            if os.path.exists(HIDDEN) and not busy():
                h = L.find_main()
                fg = win32gui.GetForegroundWindow()
                if h and fg:
                    same = fg == h or win32process.GetWindowThreadProcessId(fg)[1] == win32process.GetWindowThreadProcessId(h)[1]
                    if same:
                        unhide(h, activate=True)
        except Exception:
            pass
        stop.wait(0.15)


def red_clusters(a, x0, x1, y0, y1, min_px=12):
    """在区域里找微信未读红点/红色数字气泡（实心红圆）。返回 [(cx, cy, w, h)]。"""
    r = a[y0:y1, x0:x1]
    m = (r[:, :, 0] >= 225) & (r[:, :, 1] <= 95) & (r[:, :, 2] <= 95)
    ys, xs = np.nonzero(m)
    pts = set(zip(ys.tolist(), xs.tolist()))
    out = []
    while pts:
        p = pts.pop(); st = [p]; c = [p]
        while st:
            yy, xx = st.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    q = (yy + dy, xx + dx)
                    if q in pts:
                        pts.remove(q); st.append(q); c.append(q)
        if len(c) >= min_px:
            cy = [q[0] for q in c]; cx = [q[1] for q in c]
            w = max(cx) - min(cx) + 1; h = max(cy) - min(cy) + 1
            fill = len(c) / float(w * h)
            if 0.45 <= fill and 0.6 <= w / float(h) <= 3.5:
                out.append((x0 + (min(cx) + max(cx)) / 2.0, y0 + (min(cy) + max(cy)) / 2.0, w, h))
    return out


def is_mosaic(a, box):
    """群聊默认头像是“小头像拼图”：拼块之间有贯穿整个头像的浅灰缝。"""
    x0, y0, x1, y1 = [int(v) for v in box]
    r = a[y0:y1, x0:x1]
    if r.size == 0:
        return False
    n, m = r.shape[1], r.shape[0]
    g = (np.ptp(r, axis=2) <= 8) & (r.min(axis=2) >= 212) & (r.max(axis=2) <= 246)
    cols = g.mean(axis=0)[int(n * .15):int(n * .85)]
    rows = g.mean(axis=1)[int(m * .15):int(m * .85)]
    if not cols.size or not rows.size:
        return False
    c, w = cols.max(), rows.max()
    return bool((c >= 0.85 and w >= 0.85) or (max(c, w) >= 0.95 and min(c, w) >= 0.6))

def norm_name(s):
    s = s.strip()
    s = re.sub(r'[\.．。…·、,，“"]+$', '', s)
    return s.strip()


TIME_TAIL = re.compile(r'\s*(昨天\s*\d{1,2}[:：]\d{2}|\d{1,2}[:：]\d{2}|昨天|前天|星期[一二三四五六日天]|周[一二三四五六日天]|'
                       r'\d{2,4}[/年-]\d{1,2}[/月-]\d{1,2}日?|\d{1,2}[/月]\d{1,2}日?)$')
TIME_RE = re.compile(r'^' + TIME_TAIL.pattern.lstrip(r'\s*'))


def split_time(t):
    m = TIME_TAIL.search(t)
    if m and m.start() > 0:
        return t[:m.start()].strip(), m.group(1).replace(' ', '')
    return t.strip(), ''


def avatar_rows(a, lx, s, top):
    """按头像找出每一行会话：头像列里“非背景”像素占多数的连续段，高约 36 逻辑像素。"""
    H = a.shape[0]
    xs = np.arange(int(lx + 14 * s), int(lx + 46 * s))
    bgx = int(lx + 4 * s)
    bg = a[top:H, bgx][:, None, :]
    on = (np.abs(a[top:H][:, xs] - bg).max(axis=2) > 10).mean(axis=1) > 0.5
    runs = []
    y = 0
    n = len(on)
    while y < n:
        if on[y]:
            y0 = y
            while y < n and on[y]:
                y += 1
            if runs and y0 - runs[-1][1] < 6 * s:
                runs[-1][1] = y
            else:
                runs.append([y0, y])
        y += 1
    return [(top + r0, top + r1) for r0, r1 in runs if 30 * s <= r1 - r0 <= 41 * s and top + r1 < H - 2]


def last_bubble_mine(lay):
    """聊天区最下面一个气泡是不是我发的（绿色）。返回 True / False / None（看不出来）。"""
    a, s = lay.a, lay.s
    x0, x1 = lay.list_right + int(10 * s), lay.W - int(10 * s)
    y0, y1 = int(80 * s), lay.H - int(190 * s)
    if y1 <= y0 or x1 <= x0:
        return None
    r = a[y0:y1, x0:x1]
    bg = a[int(100 * s), x0]
    diff = (np.abs(r - bg).max(axis=2) > 6).sum(axis=1)
    ys = np.nonzero(diff > 30)[0]
    if not ys.size:
        return None
    yb = ys[-1]
    seg = r[max(0, yb - int(40 * s)):yb + 1]
    green = (seg[:, :, 1] > 190) & (seg[:, :, 1] - seg[:, :, 0] > 40) & (seg[:, :, 1] - seg[:, :, 2] > 50)
    return bool(green.sum() > 40)


def has_bell(a, ay0, lx, rx, s, bgc):
    """免打扰铃铛：预览行最右边一块约 10 逻辑像素宽的图形，和前面的文字（“...”）之间隔开一段空白。"""
    z = a[int(ay0 + 22 * s):int(ay0 + 38 * s), int(lx + 54 * s):int(rx - 10 * s)]   # 不含最右边的滚动条
    if not z.size:
        return False
    col = (np.abs(z - bgc).max(axis=2) > 40).any(axis=0)
    xs = np.nonzero(col)[0]
    runs = []
    for x in xs:
        if runs and x - runs[-1][1] <= 2:
            runs[-1][1] = x
        else:
            runs.append([x, x])
    if len(runs) < 2:
        return False
    w = runs[-1][1] - runs[-1][0] + 1
    gap = runs[-1][0] - runs[-2][1]
    return bool(7 * s <= w <= 13 * s and gap >= 6 * s)


def ensure_tall(h, s):
    """窗口太矮时会话列表只显示几行，新消息容易落在可见范围外：拉到工作区高度（不激活、不改 Z 顺序）。"""
    l, t, r, b = win32gui.GetWindowRect(h)
    mon = win32api.GetMonitorInfo(win32api.MonitorFromWindow(h, 2))['Work']
    want = mon[3] - mon[1]
    if b - t >= want * 0.9:
        return False
    win32gui.SetWindowPos(h, 0, l, mon[1], r - l, want, 0x0004 | 0x0010)
    time.sleep(0.6)
    log('heighten', l, t, r, b, '->', mon[1], want)
    return True


def scroll_list_top(h, lay):
    """后台给会话列表发滚轮消息滚回顶部（不动鼠标、不抢焦点）。"""
    l, t, r, b = win32gui.GetWindowRect(h)
    x = int(l + (lay.list_left + lay.list_right) / 2)
    y = int(t + lay.H / 2)
    for _ in range(8):
        win32gui.PostMessage(h, win32con.WM_MOUSEWHEEL, (120 * 5) << 16, ((y & 0xFFFF) << 16) | (x & 0xFFFF))
        time.sleep(0.05)
    time.sleep(0.6)


def scan(h=None, fix_scroll=False):
    h = h or L.find_main()
    if not h:
        return {'status': 'no_wechat', 'msg': '没找到微信窗口（微信没开？）'}
    if win32gui.IsIconic(h):
        return {'status': 'minimized', 'msg': '微信窗口最小化了；你不操作键鼠时会自动还原到最底层'}
    s = L.dpi_scale(h)
    img = L.capture(h)
    lay = Layout(img, s)
    if lay.blank():
        return {'status': 'closed', 'msg': '微信主窗口被关到托盘了；你不操作键鼠时会自动从右下角托盘打开、放到最底层'}
    if lay.compact():
        if os.path.exists(HIDDEN):      # 托盘模式下用户看不到，可以随便调；用户打开着的窗口不动
            widen(h, s)
            img = L.capture(h)
            lay = Layout(img, s)
        if lay.compact() or lay.blank():
            return {'status': 'compact', 'msg': '微信窗口太窄，会话列表被收起来了，暂时读不到；关掉微信（进托盘模式）或把窗口拉宽就好'}
    a = lay.a
    lx, rx = lay.list_left, lay.list_right
    top = int(56 * s)
    # 导航栏“聊天”图标上的红色数字＝非免打扰会话的未读总数
    total = 0
    nav = red_clusters(a, int(20 * s), lx, int(70 * s), int(140 * s))
    if nav:
        cx, cy, w, hh = nav[0]
        if w >= 10.5 * s:
            v = L.rec_badge(img, (cx - w / 2 - 1, cy - hh / 2 - 1, cx + w / 2 + 1, cy + hh / 2 + 1))
            total = v if v is not None else -1
        else:
            total = -1  # 只有小红点
    badges = red_clusters(a, int(lx + 30 * s), int(lx + 56 * s), top, lay.H)
    tx0 = lx + 54 * s
    out = []
    for ay0, ay1 in avatar_rows(a, lx, s, top):
        line1, c1 = L.rec_line(img, (tx0, ay0 - 3 * s, rx - 6 * s, ay0 + 19 * s))
        line2, c2 = L.rec_line(img, (tx0, ay0 + 19 * s, rx - 28 * s, ay0 + 39 * s))
        name, tm = split_time(line1)
        name = norm_name(name)
        if not name:
            continue
        unread = None; count = None
        for bx, by, bw, bh in badges:
            if ay0 - 8 * s <= by <= ay0 + 10 * s:
                if bw >= 10.5 * s:
                    unread = 'num'
                    count = L.rec_badge(img, (bx - bw / 2 - 1, by - bh / 2 - 1, bx + bw / 2 + 1, by + bh / 2 + 1))
                else:
                    unread = 'dot'
                break
        px = a[int(ay0 + 18 * s), int(lx + 4 * s)]
        selected = bool(px[1] > 140 and px[0] < 80)
        bgc = a[int(ay0 + 30 * s), int(lx + 4 * s)]
        muted = (not selected) and has_bell(a, ay0, lx, rx, s, bgc)
        mosaic = is_mosaic(a, (lx + 12 * s, ay0 - 1, lx + 48 * s + 1, ay1 + 1))
        prev = line2.strip()
        sender_prefix = bool(re.match(r'^(\[\d+条\])?\s*[^\s:：\[\]]{1,20}[:：]', prev))
        out.append({'name': name, 'time': tm, 'preview': prev, 'conf': round(min(c1, c2), 2),
                    'unread': unread, 'count': count, 'muted': muted, 'selected': selected,
                    'mosaic': mosaic, 'sender_prefix': sender_prefix, 'y': int(ay0)})
    # 有未读、可见范围里却没有带数字的未读：列表多半被往下滚了。只在托盘模式（窗口在屏幕外，用户看不到）时滚回顶部再读；
    # 用户自己打开着的窗口不动
    if fix_scroll and total and total > 0 and not any(o['unread'] == 'num' for o in out) \
            and os.path.exists(HIDDEN) and win32gui.GetForegroundWindow() != h:
        scroll_list_top(h, lay)
        log('scroll list to top (total_unread=%s)' % total)
        return scan(h, fix_scroll=False)
    for o in out:
        if o['count'] == 0:
            o['count'] = None
    return {'status': 'ok', 'total_unread': total, 'rows': out, 'ts': time.time(), 'last_mine': last_bubble_mine(lay),
            'layout': [lx, rx, round(s, 2), lay.W, lay.H]}


def classify(r, conf):
    """返回 'private' / 'maybe'（多半是私聊，但有点像群） / 'group' / 'other'。"""
    n = r['name']
    if n in conf['private']:
        return 'private'
    if n in conf['ignore'] or n in NOT_PRIVATE:
        return 'other'
    if n in conf['groups']:
        return 'group'
    if r['mosaic']:
        return 'group'
    quiet = r['muted'] or r['unread'] == 'dot' or re.match(r'^\[\d+条\]', r['preview'] or '')
    if quiet:
        # 开了免打扰的会话绝大多数是群；真要提醒某个免打扰的好友，把名字加进 config.json 的 private
        return 'group'
    if r['sender_prefix']:
        return 'maybe'
    return 'private'


# ---------------------------------------------------------------- 常驻监看
def write_feed(feed):
    tmp = FEED + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(feed, f, ensure_ascii=False)
    os.replace(tmp, FEED)


def loop(interval=4.0):
    if wxacct.ACCT != '1':
        raise SystemExit('常驻识别只给主号用；副号的新消息用 wxr --acct 2 或 cui-watch wechat 名字 --acct 2')
    try:
        with open(FEED, encoding='utf-8') as f:
            feed = json.load(f)
    except Exception:
        feed = {'seq': 0, 'events': []}
    feed['pid'] = os.getpid()
    import threading
    threading.Thread(target=watch_user_open, args=(threading.Event(),), daemon=True).start()
    last = {}          # name -> (unread, count, preview)
    last_total = None
    hidden_since = None
    last_reopen = 0
    last_tall = 0
    off_pending = None
    first = True
    while True:
        if busy():                 # 正在发送 / 读取：别插手
            time.sleep(1)
            continue
        conf = load_conf()
        # 微信被关到托盘 / 最小化：用户键鼠空闲时自动打开并放到最底层（config.json 里 auto_reopen=false 可关）
        if conf.get('auto_reopen', True) and feed.get('status') in ('closed', 'minimized'):
            if hidden_since is None:
                hidden_since = time.time()
            if time.time() - hidden_since >= 10 and time.time() - last_reopen >= 60 and idle_seconds() >= conf.get('reopen_idle', 20) and not fg_episode():
                last_reopen = time.time()
                try:
                    hh = L.find_main()
                    if hh and win32gui.IsIconic(hh):
                        unminimize_quietly(hh)
                    elif hh:
                        reopen_from_tray(hh)
                except Exception:
                    log('reopen error', traceback.format_exc())
        else:
            hidden_since = None
        if conf.get('auto_reopen', True) and feed.get('status') == 'ok' and time.time() - last_tall >= 60 and os.path.exists(HIDDEN):
            last_tall = time.time()
            try:
                hh = L.find_main()
                if hh and not win32gui.IsIconic(hh):
                    ensure_tall(hh, L.dpi_scale(hh))
            except Exception:
                log('heighten error', traceback.format_exc())
        try:
            r = scan(fix_scroll=True)
        except Exception as e:
            r = {'status': 'error', 'msg': repr(e)}
            log('scan error', traceback.format_exc())
        feed['hb'] = time.time()
        feed['status'] = r.get('status')
        feed['msg'] = r.get('msg', '')
        seq_at_tick_start = feed['seq']
        if r.get('status') == 'ok':
            feed['total_unread'] = r.get('total_unread')
            cur = {}
            unread_now = []
            for row in r['rows']:
                kind = classify(row, conf)
                key = row['name']
                st = (row['unread'], row['count'], row['preview'])
                cur[key] = st
                if kind not in ('private', 'maybe'):
                    continue
                if row['unread']:
                    unread_now.append({'name': key, 'preview': row['preview'], 'count': row['count'], 'time': row['time']})
                old = last.get(key)
                new_msg = False
                if row['unread'] and (old is None or old[0] is None or old[2] != row['preview'] or
                                      (row['count'] or 0) > (old[1] or 0)):
                    new_msg = True
                # 正打开着的私聊：没有红点，但预览变了
                if row['selected'] and old is not None and old[2] != row['preview'] and row['preview'] and r.get('last_mine') is False:
                    new_msg = True
                if new_msg and not first:
                    feed['seq'] += 1
                    ev = {'seq': feed['seq'], 'ts': time.time(), 'name': key, 'preview': row['preview'],
                          'count': row['count'], 'time': row['time'], 'open': row['selected'], 'maybe_group': kind == 'maybe'}
                    feed['events'].append(ev)
                    log('event', json.dumps(ev, ensure_ascii=False))
                elif new_msg and first and row['unread']:
                    # 启动时已经存在的未读，也提示一次
                    feed['seq'] += 1
                    feed['events'].append({'seq': feed['seq'], 'ts': time.time(), 'name': key, 'preview': row['preview'],
                                           'count': row['count'], 'time': row['time'], 'open': False, 'startup': True})
            # 兜底：左侧“聊天”图标上的未读总数涨了，但可见的各行都没变化（列表被滚动过，新消息那行不在可见范围）
            tot = r.get('total_unread')
            changed_any = any(last.get(k) != v for k, v in cur.items())
            # 要连续两次（约 8 秒）都找不到才提醒：中间那次通常已经滚回顶部找到了；用户正在用微信时不提醒
            wx_fg = win32gui.GetForegroundWindow() == L.find_main()
            rose = (not first and isinstance(tot, int) and isinstance(last_total, int) and tot > last_total)
            new_private = feed['seq'] > seq_at_tick_start
            if off_pending is None:
                if rose and not changed_any and not new_private and not wx_fg:
                    off_pending = (last_total, tot)
            else:
                base, _ = off_pending
                off_pending = None
                if not new_private and not changed_any and not wx_fg and isinstance(tot, int) and tot > base:
                    feed['seq'] += 1
                    ev = {'seq': feed['seq'], 'ts': time.time(), 'name': '（列表里没看到）',
                          'preview': '微信未读数从 %d 变成 %d，新消息不在会话列表的可见范围内' % (base, tot),
                          'count': tot - base, 'time': '', 'open': False, 'offscreen': True}
                    feed['events'].append(ev)
                    log('event', json.dumps(ev, ensure_ascii=False))
            if isinstance(tot, int) and tot >= 0:
                last_total = tot
            feed['unread'] = unread_now
            # 不在当前可见列表里的会话保留旧状态（滚出可视区不算“读了”）
            for k, v in cur.items():
                last[k] = v
            first = False
        feed['events'] = feed['events'][-200:]
        try:
            write_feed(feed)
        except Exception:
            log('feed write error', traceback.format_exc())
        time.sleep(interval)


# ---------------------------------------------------------------- 打开聊天 / 发送
def chat_header(h):
    """当前聊天区标题（OCR）。"""
    img = L.capture(h)
    lay = Layout(img, L.dpi_scale(h))
    s = lay.s
    t = L.ocr(img, (lay.list_right + int(8 * s), int(30 * s), lay.W - int(150 * s), int(80 * s)), up=1)
    t = [x for x in t if x[1] < 75 * s]
    return ''.join(x[4] for x in sorted(t, key=lambda x: x[0])).strip(), img, lay


def same_name(a, b):
    def k(x):
        # OCR 常把半角括号/横杠认成全角或“一”，两边统一后再比
        x = x.translate(str.maketrans({'（': '(', '）': ')', '—': '-', '－': '-', '一': '-'}))
        return re.sub(r'[\s…\.·]', '', x)
    return k(a) == k(b)


def popup_windows(h):
    """和主窗口同进程、新出现的可见顶层窗口（搜索弹窗类名 Qt…ToolSaveBits）。"""
    import win32process
    _, pid = win32process.GetWindowThreadProcessId(h)
    res = []
    def cb(x, _):
        try:
            if x != h and win32gui.IsWindowVisible(x) and win32process.GetWindowThreadProcessId(x)[1] == pid \
                    and 'ToolSaveBits' in win32gui.GetClassName(x):
                res.append(x)
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    return res


FILEHELPER = '文件传输助手'


def canon_name(name):
    """filehelper / 文件传输助手 都按微信里显示的「文件传输助手」处理（12-21）。"""
    n = (name or '').strip()
    return FILEHELPER if n.lower() in ('filehelper', 'file transfer', FILEHELPER) else n


def group_title_ok(title, name):
    """白名单群（12-21）：标题必须是「群名(人数)」——带人数才算确认是群，去掉人数后和群名一字不差（只去空格，不做 OCR 容错）。"""
    m = re.match(r'^(.*?)[\(（](\d+)[\)）]$', re.sub(r'\s', '', title or ''))
    return bool(m) and m.group(1) == re.sub(r'\s', '', name)


def title_ok(title, name):
    """聊天标题和要找的名字完全一致。文件传输助手只认一字不差（去空格后全等），不做任何 OCR 容错。"""
    if name == FILEHELPER:
        return re.sub(r'\s', '', title or '') == FILEHELPER
    return same_name(title or '', name)


# 测试钩子（只允许目标是文件传输助手）：--test-mismatch=pre_paste / pre_enter 让对应那次复核故意按一个不存在的名字核对，验证“对不上就不粘贴/不回车、清空”的分支
TEST_MISMATCH = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('--test-mismatch=')), '')
TEST_STAGE = {'粘贴前复核': 'pre_paste', '发送前复核': 'pre_enter'}


def recheck(h, name, why, group=False):
    """粘贴前 / 按回车前再核一次：微信主窗口在前台、当前聊天标题完全一致、不是群。返回 None 表示通过，否则是原因。"""
    if TEST_MISMATCH and name == FILEHELPER and TEST_STAGE.get(why) == TEST_MISMATCH:
        name = '后勤测试不存在的名字ZZ'
    import wxacct
    bad = wxacct.window_ok(h)          # 双开：窗口必须属于指定的号，查不出也停
    if bad:
        return '%s：%s，已停止' % (why, bad)
    f = win32gui.GetForegroundWindow()
    if f != h:
        return '%s：前台已经不是微信主窗口（是「%s」），已停止' % (why, win32gui.GetWindowText(f)[:30])
    title, _, _ = chat_header(h)
    if group:
        if not group_title_ok(title, name):
            return '%s：当前聊天标题是「%s」，不是白名单群「%s」（要求「群名(人数)」一字不差），已停止' % (why, title, name)
        return None
    if re.search(r'[\(（]\d+[\)）]$', title):
        return '%s：当前聊天是群聊「%s」，已停止' % (why, title)
    if not title_ok(title, name):
        return '%s：当前聊天标题是「%s」，和「%s」对不上，已停止' % (why, title, name)
    return None


def abort_input(h):
    """放弃这次发送：微信确实在前台时才清空输入框（Ctrl+A、Delete），免得删到老板别的窗口里的字；剪贴板由 restore_fg 还原/清空。"""
    if win32gui.GetForegroundWindow() == h:
        L.key(win32con.VK_CONTROL, ord('A')); time.sleep(0.05); L.key(win32con.VK_DELETE)
        return True
    return False


OK_SECTIONS = ('联系人', '功能', '最常使用', '好友')
SECTION_WORDS = ('联系人', '群聊', '功能', '最常使用', '好友', '聊天记录', '收藏', '公众号', '服务号', '小程序', '视频号',
                 '搜索网络结果', '文章', '企业微信联系人', '朋友圈', '直播', '表情', '音乐', '百科', '问一问', '搜一搜')


def selected_kind(h):
    """打开聊天后，会话列表里高亮那一行的分类（防止误开群聊）。"""
    r = scan(h)
    for row in r.get('rows', []):
        if row['selected']:
            return classify(row, load_conf()), row
    return None, None


_WAS_HIDDEN = False


BUSY = os.path.join(HERE, 'busy.lock')
_KEEP_DLG = False   # addfriend stage=confirm：把填好的申请框留给 mini 上的 pcctl 去点确定


def fg_episode():
    """有员工正在用 pcctl 做前台操作（%LOCALAPPDATA%\\ClaudeHubFg\\episode.txt 没到期）：后台的自动点击先别插手。"""
    try:
        a = open(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'ClaudeHubFg', 'episode.txt'), encoding='utf-8').read().strip().split('\t')
        return len(a) >= 3 and time.time() < float(a[2])
    except Exception:
        return False


def busy():
    try:
        return time.time() - os.path.getmtime(BUSY) < 90
    except OSError:
        return False


def open_chat(name, group=False):
    """点会话列表上方的放大镜，搜 name，在“联系人/功能/最常使用”里找完全同名的一项点开。
    返回 (ok, 说明, 窗口句柄, 打开前的前台窗口)。"""
    name = canon_name(name)
    h = L.find_main()
    if not h:
        return False, '没找到微信窗口', 0, 0
    import wxacct
    bad = wxacct.window_ok(h)
    if bad:
        return False, bad + '，没有动微信', 0, 0
    prev = win32gui.GetForegroundWindow()
    open(BUSY, 'w').close()        # 告诉后台识别先停一停
    global _WAS_HIDDEN
    _WAS_HIDDEN = is_hidden(h)
    if _WAS_HIDDEN:
        unhide(h)                 # 托盘模式：先挪回屏幕上才能点；发完再藏回去
        time.sleep(0.3)
    if win32gui.IsIconic(h):
        win32gui.ShowWindow(h, win32con.SW_RESTORE)
        time.sleep(0.6)
    img = L.capture(h)
    lay = Layout(img, L.dpi_scale(h))
    if lay.blank():
        reopen_from_tray(h, to_back=False)
        img = L.capture(h)
        lay = Layout(img, L.dpi_scale(h))
        if lay.blank():
            return False, '微信主窗口被关到托盘了，从托盘自动打开没成功，请手动点开微信', h, prev
    if lay.compact():
        widen(h, lay.s)
        img = L.capture(h)
        lay = Layout(img, L.dpi_scale(h))
        if lay.compact():
            return False, '微信窗口太窄（会话列表被收起了），自动拉宽没成功，请手动拉宽再发', h, prev
    s = lay.s
    if not L.activate(h):
        return False, '没能把微信切到前台', h, prev
    time.sleep(0.3)
    title, _, _ = chat_header(h)          # 切到前台、画面稳定后再读标题（12-21：刚挪回屏幕时读到的标题可能不准，白白多搜一次）
    tok = (lambda tt: group_title_ok(tt, name)) if group else (lambda tt: title_ok(tt, name))
    if not tok(title):
        l, t, r, b = win32gui.GetWindowRect(h)
        before = set(popup_windows(h))
        if not L.click_in(h, l + lay.list_right - 62 * s, t + 55 * s):
            return False, '搜索按钮的位置被别的窗口挡住了，没有点（防止点到别的程序）', h, prev
        pop = None
        for _ in range(15):
            time.sleep(0.15)
            new = [x for x in popup_windows(h) if x not in before]     # 只认这次新弹出来的搜索框（12-21：不再拿旧弹窗凑数）
            if new:
                pop = new[0]; break
        if not pop:
            return False, '点了搜索按钮，但没看到搜索框弹出来', h, prev
        if not L.fg_is(h):
            return False, '搜索框弹出后前台不是微信，没有粘贴', h, prev
        L.set_clip(name)
        for attempt in range(2):
            if attempt:      # 第一次没粘进去（弹窗里还是“最近在搜”）：再点一下搜索框，全选后重粘（12-21）
                if not L.fg_is(h) or not L.click_in(h, l + lay.list_right - 62 * s, t + 55 * s):
                    L.key(win32con.VK_ESCAPE)
                    return False, '重试粘贴搜索词时前台不是微信 / 搜索框被挡住，已停止', h, prev
                time.sleep(0.4)
                if not win32gui.IsWindow(pop) or not win32gui.IsWindowVisible(pop):
                    new = [x for x in popup_windows(h) if x not in before]
                    if not new:
                        return False, '重试时搜索框没弹出来，已停止', h, prev
                    pop = new[0]
                L.key(win32con.VK_CONTROL, ord('A'))
            L.key(win32con.VK_CONTROL, ord('V'))
            time.sleep(1.4)
            pimg = L.capture(pop)
            pl, pt, pr, pb = win32gui.GetWindowRect(pop)
            res = L.ocr(pimg)
            res.sort(key=lambda q: q[1])
            if not any('最近在搜' in q[4] for q in res):
                break
            log('search paste not taken, attempt', attempt + 1)
        # 第一行是搜索框本身，核对一下确实输进去了
        # 新版微信的搜索弹窗有时不含输入框本身（第一行直接是“联系人”分区），这时跳过这项核对，
        # 后面仍要求“联系人”分区里有名字完全一致的一项
        # 分区标题前的小图标会被 OCR 认成单独一个字（副号实测：“六”+“搜索网络结果”），所以看第一行里有没有分区标题（12-23）
        box_missing = any(q[1] - res[0][1] < 15 and (q[4].replace(' ', '') in SECTION_WORDS or q[4].replace(' ', '').startswith('搜索网络')) for q in res)
        if not res or (not box_missing and not same_name(res[0][4], name)):
            L.key(win32con.VK_ESCAPE)
            pimg.save(os.path.join(HERE, 'last_search%s.png' % SFX))
            return False, '搜索框里的字和要找的名字对不上（截图 last_search.png）', h, prev
        sec = None; target = None
        for x, y, w, hh, txt in (res if box_missing else res[1:]):
            tt = txt.replace(' ', '')
            if tt in SECTION_WORDS or tt.startswith('搜索网络'):
                sec = tt; continue
            if group:
                if sec in ('群聊', '最常使用') and re.sub(r'\s', '', tt) == re.sub(r'\s', '', name):   # 白名单群：只认“群聊/最常使用”分区里一字不差的（常用的群会出现在“最常使用”，12-22）；打开后还要求标题带人数
                    target = (x + w / 2, y + hh / 2); break
            elif sec in OK_SECTIONS and title_ok(tt, name):
                target = (x + w / 2, y + hh / 2); break
        if not target:
            L.key(win32con.VK_ESCAPE)
            pimg.save(os.path.join(HERE, 'last_search%s.png' % SFX))
            return False, '搜索结果的“%s”里没有名字完全一致的「%s」（截图 last_search.png；识别到：%s）' % ('群聊/最常使用' if group else '联系人/功能/最常使用', name, ' | '.join(q[4] for q in res)), h, prev
        if not L.click_in(h, pl + target[0], pt + target[1]):
            L.key(win32con.VK_ESCAPE)
            return False, '搜索结果的位置不在微信窗口上（被别的窗口挡住），没有点', h, prev
        time.sleep(1.0)
    title, img, lay = chat_header(h)
    if group:
        if not group_title_ok(title, name):
            return False, '打开的聊天标题是「%s」，不是白名单群「%s」（要求「群名(人数)」一字不差），已停止' % (title, name), h, prev
        return True, title, h, prev
    if re.search(r'[\(（]\d+[\)）]$', title):
        return False, '打开的是群聊「%s」，拒绝' % title, h, prev
    if not title_ok(title, name):
        return False, '打开的聊天标题是「%s」，和「%s」对不上，已停止' % (title, name), h, prev
    kind, row = selected_kind(h)
    if kind == 'group':
        return False, '「%s」看起来是群聊（会话列表里是群头像/免打扰/带发言人前缀），拒绝；确实是私聊的话：wx private add %s' % (title, title), h, prev
    return True, title, h, prev


def restore_fg(prev):
    L.restore_clip()          # 老板原来剪贴板里的东西放回去
    if prev:
        try:
            L.key(win32con.VK_MENU)
            win32gui.SetForegroundWindow(prev)
        except Exception:
            pass
    try:
        os.remove(BUSY)
    except OSError:
        pass
    # 发送 / 读取前是托盘模式的，做完藏回去
    global _WAS_HIDDEN
    if _WAS_HIDDEN:
        _WAS_HIDDEN = False
        h = L.find_main()
        if h:
            time.sleep(0.2)
            hide_offscreen(h)


def send(name, text, dry=False, group=False):
    conf = load_conf()
    name = canon_name(name)
    if name in conf['groups'] and not group:
        return {'ok': False, 'msg': '「%s」在群聊名单里，不发' % name}
    ok, msg, h, prev = open_chat(name, group=group)
    if not ok:
        restore_fg(prev)
        return {'ok': False, 'msg': msg}
    # 顺序（12-21）：打开聊天并核对标题 → 点输入框 → 再核一次 → 粘贴 → 回车前再核一次 → 回车。任何一步不对：不按回车，清空输入框和剪贴板
    s = L.dpi_scale(h)
    l, t, r, b = win32gui.GetWindowRect(h)
    img = L.capture(h); lay = Layout(img, s)
    ix = l + (lay.list_right + lay.W) / 2
    iy = t + lay.H - 90 * s
    if not L.click_in(h, ix, iy):
        restore_fg(prev)
        return {'ok': False, 'msg': '输入框位置被别的窗口挡住了，没有点、没有粘贴'}
    time.sleep(0.15)
    why = recheck(h, name, '粘贴前复核', group)
    if why:
        restore_fg(prev)
        return {'ok': False, 'msg': why + '（没有粘贴、没有发送）'}
    L.set_clip(text)
    L.key(win32con.VK_CONTROL, ord('V')); time.sleep(0.35)
    if dry:
        img = L.capture(h); img.save(os.path.join(HERE, 'last_send%s.png' % SFX))
        abort_input(h)          # 草稿模式：把输入框清空，不发送
        restore_fg(prev)
        return {'ok': True, 'dry': True, 'msg': '已在「%s」的输入框里试填（未发送，已清空）' % msg}
    why = recheck(h, name, '发送前复核', group)
    if why:
        cleared = abort_input(h)
        L.capture(h).save(os.path.join(HERE, 'last_send%s.png' % SFX))
        restore_fg(prev)
        return {'ok': False, 'msg': why + '（没有按回车；输入框%s，剪贴板已还原）' % ('已清空' if cleared else '因微信不在前台没去清，请看一眼')}
    L.key(win32con.VK_RETURN); time.sleep(0.9)
    img = L.capture(h); img.save(os.path.join(HERE, 'last_send%s.png' % SFX))
    # 校验：聊天区（标题栏以下、输入框以上）右侧应出现刚发的内容
    lay = Layout(img, s)
    tail = L.ocr(img, (lay.list_right + (lay.W - lay.list_right) * 0.25, int(80 * s), lay.W, lay.H - int(152 * s)))      # 截到输入框上沿（12-23：原来少截一行，最底下那条看不到）
    seen = re.sub(r'[\W_]', '', ''.join(x[4] for x in tail))
    probe = re.sub(r'[\W_]', '', text)
    restore_fg(prev)
    verified = bool(probe) and (probe[:8] in seen or probe[-8:] in seen)
    return {'ok': True, 'verified': verified, 'to': msg,
            'msg': '已发送给「%s」' % msg + ('' if verified else '（没能在截图里核对到原文，请看 last_send.png）')}


def read_chat(name, n=12):
    ok, msg, h, prev = open_chat(name)
    if not ok:
        restore_fg(prev)
        return {'ok': False, 'msg': msg}
    time.sleep(0.4)
    img = L.capture(h); s = L.dpi_scale(h); lay = Layout(img, s)
    restore_fg(prev)
    x0, x1 = lay.list_right, lay.W
    a = lay.a
    bg = a[int(100 * s), int(x0 + 12 * s)]
    lines = L.ocr(img, (x0, int(80 * s), x1, lay.H - int(190 * s)))
    msgs = []
    for x, y, w, hh, t in sorted(lines, key=lambda q: (q[1], q[0])):
        px = a[int(y + hh / 2), max(int(x0), int(x - 5 * s))]
        if px[1] > 190 and px[1] - px[0] > 40 and px[1] - px[2] > 50:
            who = 'me'
        elif np.abs(px - bg).max() > 5:
            who = 'them'
        else:
            who = 'time'
        if msgs and msgs[-1]['who'] == who and who != 'time' and y - msgs[-1]['y'] < 34 * s:
            msgs[-1]['text'] += ('' if re.search(r'[\u4e00-\u9fff，。！？、]$', msgs[-1]['text']) else ' ') + t
            msgs[-1]['y'] = y
        else:
            msgs.append({'who': who, 'text': t, 'y': y})
    for m in msgs:
        m.pop('y', None)
    return {'ok': True, 'chat': msg, 'messages': msgs[-n:]}


# ---------------------------------------------------------------- 加好友
def _proc_windows(h):
    """和主窗口同进程、当前可见的顶层窗口（句柄, 类名）。"""
    import win32process
    _, pid = win32process.GetWindowThreadProcessId(h)
    res = []
    def cb(x, _):
        try:
            if win32gui.IsWindowVisible(x) and win32process.GetWindowThreadProcessId(x)[1] == pid:
                res.append((x, win32gui.GetClassName(x)))
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    return res


def _find_click(win, keywords, box=None, up=1, must=True):
    """在某个窗口里 OCR 找含任一关键词的元素并点它（点中间）。返回命中的文字或 None。"""
    img = L.capture(win)
    l, t, r, b = win32gui.GetWindowRect(win)
    rows = L.ocr(img, box=box, up=up)
    for x, y, w, hh, txt in rows:
        flat = txt.replace(' ', '')
        for kw in keywords:
            if kw in flat:
                L.click(l + x + w / 2, t + y + hh / 2)
                return txt
    if must:
        return None
    return None


def _shot(win, tag):
    try:
        L.capture(win).save(os.path.join(HERE, 'add_%s.png' % tag))
    except Exception:
        pass


def _win_by_title(h, titles):
    """同进程、可见、标题含任一关键词的顶层窗口句柄（最后出现的）。"""
    import win32process
    _, pid = win32process.GetWindowThreadProcessId(h)
    res = []
    def cb(x, _):
        try:
            if win32gui.IsWindowVisible(x) and win32process.GetWindowThreadProcessId(x)[1] == pid:
                tt = win32gui.GetWindowText(x)
                if any(k in tt for k in titles):
                    res.append(x)
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    return res[-1] if res else 0


def _click_in(win, keywords, exclude=(), must=True, right=False):
    """在窗口里 OCR 找含任一关键词（且不含 exclude）的元素并点它。right=True 点其右侧输入区。"""
    img = L.capture(win)
    l, t = win32gui.GetWindowRect(win)[:2]
    for x, y, w, hh, txt in L.ocr(img):
        flat = txt.replace(' ', '')
        if any(k in flat for k in keywords) and not any(e in flat for e in exclude):
            if right:
                L.click(l + x + w + 60, t + y + hh / 2)
            else:
                L.click(l + x + w / 2, t + y + hh / 2)
            return txt
    return None


def _ocr_text(win):
    return ''.join(t for *_, t in L.ocr(L.capture(win))).replace(' ', '')


def add_friend(keyword, msg, remark='', dry=True, stage='send'):
    """加好友：+ → 添加朋友 → 搜微信号/手机号 → 回车 → 名片“添加到通讯录” → 填验证信息 → 发送。
    dry=True 到“填好验证信息”为止，不发送。每步存 add_*.png。返回 dict。
    注意：名片/申请框这几步需要真实非好友目标才验证得到，首次真发请盯着截图确认。"""
    h = L.find_main()
    if not h:
        return {'ok': False, 'msg': '没找到微信窗口'}
    prev = win32gui.GetForegroundWindow()
    open(BUSY, 'w').close()
    global _WAS_HIDDEN
    _WAS_HIDDEN = is_hidden(h)
    try:
        if _WAS_HIDDEN:
            unhide(h); time.sleep(0.3)
        if win32gui.IsIconic(h):
            win32gui.ShowWindow(h, win32con.SW_RESTORE); time.sleep(0.5)
        img = L.capture(h); lay = Layout(img, L.dpi_scale(h))
        if lay.blank():
            reopen_from_tray(h, to_back=False); time.sleep(0.4)
            img = L.capture(h); lay = Layout(img, L.dpi_scale(h))
            if lay.blank():
                return {'ok': False, 'msg': '微信在托盘里、自动打开没成功，请手动点开微信再试'}
        if lay.compact():
            widen(h, lay.s); time.sleep(0.3)
            img = L.capture(h); lay = Layout(img, L.dpi_scale(h))
        s = lay.s
        if not L.activate(h):
            return {'ok': False, 'msg': '没能把微信切到前台'}
        l, t, r, b = win32gui.GetWindowRect(h)

        # 关掉可能残留的“添加朋友”窗口，保证从干净状态开始
        old = _win_by_title(h, ['添加朋友'])
        if old:
            win32gui.PostMessage(old, win32con.WM_CLOSE, 0, 0); time.sleep(0.6)
            L.activate(h)

        # 1) 点列表上方的 “+”，弹出菜单
        before = set(x for x, _ in _proc_windows(h))
        L.click(l + lay.list_right - 26 * s, t + 55 * s)
        time.sleep(0.8)
        menu = [x for x, c in _proc_windows(h) if x not in before]
        if not menu:
            return {'ok': False, 'msg': '点“+”没弹出菜单（截图 add_1_menu.png）', 'stage': 'menu'}
        _shot(menu[0], '1_menu')
        # 菜单 3 项（发起群聊/添加朋友/写笔记），添加朋友是中间项：按几何位置直接点（OCR 太慢菜单会消失）
        ml, mt, mr, mb = win32gui.GetWindowRect(menu[0])
        L.click((ml + mr) / 2, mt + (mb - mt) * 0.5)
        time.sleep(1.2)
        if stage == 'menu':
            return {'ok': True, 'stage': 'menu'}

        # 2) 定位“添加朋友”窗口（标题），在搜索框里输入关键词，回车
        dlg = _win_by_title(h, ['添加朋友']) or win32gui.GetForegroundWindow()
        if not dlg or '添加朋友' not in win32gui.GetWindowText(dlg):
            return {'ok': False, 'msg': '没打开“添加朋友”窗口', 'stage': 'menu'}
        _shot(dlg, '2_addwin')
        ld, td = win32gui.GetWindowRect(dlg)[:2]
        if not _click_in(dlg, ['搜索微信号', '微信号或者手机号', '微信号', '手机号']):
            # 兜底：点窗口上部中间（搜索框一般在标题下方）
            lr = win32gui.GetWindowRect(dlg)
            L.click((lr[0] + lr[2]) / 2 - 30, td + 100)
        time.sleep(0.3)
        L.set_clip(keyword); L.key(win32con.VK_CONTROL, ord('V')); time.sleep(0.4)
        L.key(win32con.VK_RETURN); time.sleep(2.2)
        _shot(dlg, '3_searched')
        if stage == 'searched':
            return {'ok': True, 'stage': 'searched'}

        # 3) 搜索结果：名片在同一窗口下方。判断结果
        txt = _ocr_text(dlg)
        if any(k in txt for k in ('该用户不存在', '无法找到', '不存在', '无法通过')):
            return {'ok': False, 'msg': '没搜到「%s」（可能号不对或对方设置了不可搜）' % keyword, 'stage': 'searched'}
        if '发消息' in txt and '添加到通讯录' not in txt:
            return {'ok': False, 'msg': '「%s」可能已经是好友了' % keyword, 'stage': 'profile'}
        _shot(dlg, '4_profile')
        if stage == 'profile':
            return {'ok': True, 'stage': 'profile'}

        # 4) 点“添加到通讯录”
        addbtn = _click_in(dlg, ['添加到通讯录', '添加到通迅录', '加入通讯录', '添加到'])
        if not addbtn:
            return {'ok': False, 'msg': '没找到“添加到通讯录”按钮（截图 add_4_profile.png）', 'stage': 'profile'}
        time.sleep(1.2)

        # 5) 申请对话框（可能是新窗口或同窗口切换）：填验证信息
        dlg2 = win32gui.GetForegroundWindow()
        if not dlg2:
            dlg2 = dlg
        _shot(dlg2, '5_dialog')
        ld2, td2, rd2, bd2 = win32gui.GetWindowRect(dlg2)
        rows = L.ocr(L.capture(dlg2))
        vlabel = None
        for x, y, w, hh, t2 in rows:
            f = t2.replace(' ', '')
            if '验证信息' in f or '发送添加朋友' in f or '申请添加朋友' in f:
                vlabel = (x, y + hh); break
        def _norm(x):
            return re.sub(r'[\W_]', '', x or '')

        def _has(text, w):
            t = _norm(text)
            return bool(t) and (t[:6] in _norm(_ocr_text(w)))

        # 验证语：点输入框 → 全选删除 → 粘贴 → OCR 核对真的填进去了；没填进去换个位置再试一次；还不行就取消、不发（默认验证语绝不能发出去）
        spots = []
        if vlabel:
            spots.append((ld2 + vlabel[0] + 20, td2 + vlabel[1] + 24))
            spots.append((ld2 + (rd2 - ld2) / 2, td2 + vlabel[1] + 45 * L.dpi_scale(dlg2)))
        spots.append(((ld2 + rd2) / 2, td2 + 110 * L.dpi_scale(dlg2)))
        filled = False
        for (cx, cy) in spots:
            L.activate(dlg2)
            L.click(cx, cy); time.sleep(0.25)
            L.key(win32con.VK_CONTROL, ord('A')); L.key(win32con.VK_DELETE); time.sleep(0.15)
            L.set_clip(msg); L.key(win32con.VK_CONTROL, ord('V')); time.sleep(0.5)
            if _has(msg, dlg2):
                filled = True; break
        remark_ok = True
        if filled and remark:
            remark_ok = False
            for attempt in range(2):
                # 新版申请框里“备注”标签在输入框上方：点标签下方 ~24px；找不到标签再退回旧的“点标签右侧”
                hit = False
                for x, y, w, hh, t2 in L.ocr(L.capture(dlg2)):
                    if t2.replace(' ', '') in ('备注', '备注名'):
                        L.activate(dlg2); L.click(ld2 + x + 20, td2 + y + hh + 24 * L.dpi_scale(dlg2)); hit = True; break
                if hit or _click_in(dlg2, ['备注名', '备注'], right=True):
                    time.sleep(0.25)
                    L.key(win32con.VK_CONTROL, ord('A')); L.key(win32con.VK_DELETE)
                    L.set_clip(remark); L.key(win32con.VK_CONTROL, ord('V')); time.sleep(0.4)
                    if _has(remark, dlg2):
                        remark_ok = True; break
        _shot(dlg2, '6_filled')
        if not filled or not remark_ok:
            win32gui.PostMessage(dlg2, win32con.WM_CLOSE, 0, 0)      # 取消（等同点 ×），不发
            return {'ok': False, 'sent': False, 'stage': 'filled',
                    'msg': ('验证语没填进去' if not filled else '备注没填进去') + '，已取消申请、没有发送（截图 add_6_filled.png）'}
        if stage == 'confirm' and not dry:   # 12-09：确定交给 mini 上的 pcctl 用真实鼠标点（wxagent 自己发的点击微信不认）
            L.activate(dlg2); time.sleep(0.2)
            img = L.capture(dlg2); a = np.asarray(img).astype(int); H, W = a.shape[:2]; y0 = int(H * 0.75)
            r_, g_, b_ = a[y0:, :W // 2, 0], a[y0:, :W // 2, 1], a[y0:, :W // 2, 2]
            ys, xs = np.nonzero((g_ > 150) & (g_ - r_ > 80) & (g_ - b_ > 30))
            if len(xs) < 200:
                win32gui.PostMessage(dlg2, win32con.WM_CLOSE, 0, 0)
                return {'ok': False, 'sent': False, 'stage': 'confirm', 'msg': '申请框里没找到绿色“确定”按钮，已取消、没发送（截图 add_6_filled.png）'}
            cx, cy = int(np.median(xs)), int(np.median(ys)) + y0
            try:
                from PIL import ImageDraw
                im2 = img.copy(); dd = ImageDraw.Draw(im2); dd.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), outline=(255, 0, 0), width=3)
                im2.save(os.path.join(HERE, 'add_7_click.png'))
            except Exception:
                pass
            global _KEEP_DLG
            _KEEP_DLG = True
            return {'ok': True, 'stage': 'confirm', 'dialog': int(dlg2), 'fx': cx / W, 'fy': cy / H, 'to': keyword}
        if stage == 'probe':                  # 调试：填好后把申请框留着（不发送），供 UIA/点击实验，之后由调用者关掉
            return {'ok': True, 'stage': 'probe', 'dialog': int(dlg2), 'rect': [ld2, td2, rd2, bd2]}
        if dry or stage == 'filled':
            win32gui.PostMessage(dlg2, win32con.WM_CLOSE, 0, 0)
            return {'ok': True, 'dry': True, 'stage': 'filled',
                    'msg': '已填好给「%s」的好友申请并核对无误（未发送，已取消）：%s' % (keyword, msg)}

        # 6) 发送（“确定”/“发送”按钮）——以对话框消失为准，不以“点了按钮”为准
        # 点“确定”：12-09 两次实测普通 click 落进了对话框（备注框失焦）但按钮没触发。WeChat 的 Qt 窗口不暴露 UIA（无法 Invoke），
        # 所以按“像人一样点”的顺序试，每一步都只在申请框还开着时做（框关了才算发出 → 不会重复发送）：
        #   1) 先点标题栏空白让焦点离开输入框 → 鼠标移到按钮中心悬停 → 微移 → 慢按慢抬；2) 换按钮左侧三分之一再点一次（按久一点）；
        #   3) 点回备注框，按 Enter（对话框默认按钮）。
        def _btn():
            """按颜色找底部左侧的绿色“确定”按钮（不按文字匹配：上面灰色的“发送添加朋友申请”含“发送”二字，以前误点的就是它）。
            返回按钮中心（窗口内坐标）和绿色像素数；找不到返回 None。点之前存一张标了红圈的 add_7_click.png 供核对。"""
            img = L.capture(dlg2); a = np.asarray(img).astype(int)
            H, W = a.shape[:2]; y0 = int(H * 0.75)
            r, g, b_ = a[y0:, :W // 2, 0], a[y0:, :W // 2, 1], a[y0:, :W // 2, 2]
            m = (g > 150) & (g - r > 80) & (g - b_ > 30)          # 微信绿 ~(7,193,96)
            ys, xs = np.nonzero(m)
            if len(xs) < 200:
                return None
            cx, cy = int(np.median(xs)), int(np.median(ys)) + y0
            try:
                from PIL import ImageDraw
                im2 = img.copy(); d = ImageDraw.Draw(im2)
                d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), outline=(255, 0, 0), width=3)
                im2.save(os.path.join(HERE, 'add_7_click.png'))
            except Exception:
                pass
            return cx, cy, len(xs)

        def _human_click(px, py, hold=0.12):
            L.user32.SetCursorPos(int(px), int(py)); time.sleep(0.35)
            L.user32.SetCursorPos(int(px) + 2, int(py) + 1); time.sleep(0.15)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0); time.sleep(hold)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)

        def _closed(secs=6.0):
            for _ in range(int(secs / 0.25)):
                time.sleep(0.25)
                if not win32gui.IsWindow(dlg2) or not win32gui.IsWindowVisible(dlg2):
                    return True
            return False

        gone = False; clicked = None; method = ''
        sc = L.dpi_scale(dlg2)
        for step in (1, 2, 3):
            if not win32gui.IsWindow(dlg2) or not win32gui.IsWindowVisible(dlg2):
                gone = True; break
            L.activate(dlg2)
            l2, t2_, r2, b2 = win32gui.GetWindowRect(dlg2)
            bt = _btn()
            if step in (1, 2):
                if not bt:
                    continue                                                   # 没找到绿色按钮就不乱点
                clicked = '确定'
                L.click(l2 + 24 * sc, t2_ + 14 * sc); time.sleep(0.3)        # 标题栏左侧空白：让焦点离开备注框
                cx, cy, _n = bt
                _human_click(l2 + cx + (0 if step == 1 else -12 * sc), t2_ + cy, hold=0.12 if step == 1 else 0.25)
                method = '点击绿色确定按钮（第 %d 次，窗口内坐标 %d,%d）' % (step, cx, cy)
            else:
                for x, y, w, hh, tt in L.ocr(L.capture(dlg2)):          # 点回“备注”输入框（标签下方），再回车
                    if tt.replace(' ', '') in ('备注', '备注名'):
                        L.click(l2 + x + 20, t2_ + y + hh + 24 * sc); time.sleep(0.2); break
                L.key(win32con.VK_RETURN)
                method = '回车'
            if _closed():
                gone = True; break
        if not gone:
            _shot(dlg2, '7_sent')
            win32gui.PostMessage(dlg2, win32con.WM_CLOSE, 0, 0)      # 没发出去：取消掉，别把对话框留在老板屏幕上
            return {'ok': False, 'sent': False, 'to': keyword,
                    'msg': '三种方式（两种点法+回车）都没让申请框关闭（%s），判定没发出去，已取消（截图 add_7_sent.png）——请别重试，告诉后勤' % ('找到了确定按钮' if clicked else '没找到确定按钮')}
        return {'ok': True, 'sent': True, 'to': keyword, 'method': method, 'msg': '已发送给「%s」的好友申请（申请框已关闭，用的是：%s）' % (keyword, method)}
    finally:
        # 不管成败，把这次流程留下的“申请添加朋友”/“添加朋友”窗口都关掉（等同取消），不留在老板屏幕上（probe 调试除外）
        keep = stage == 'probe' or _KEEP_DLG
        try:
            for _ in range(0 if keep else 3):
                w = _win_by_title(h, ['申请添加朋友', '添加朋友'])
                if not w:
                    break
                win32gui.PostMessage(w, win32con.WM_CLOSE, 0, 0); time.sleep(0.4)
        except Exception:
            pass
        try:
            os.remove(BUSY)
        except OSError:
            pass
        if keep:
            L.restore_clip()                  # 框留给 pcctl 去点：只放回剪贴板，不切走前台（不然框会被挡住）
        else:
            restore_fg(prev)


def dlg_closed(h, secs=6.0):
    """申请框（句柄 h）在 secs 秒内关掉了吗。"""
    for _ in range(int(secs / 0.25)):
        if not win32gui.IsWindow(h) or not win32gui.IsWindowVisible(h):
            return True
        time.sleep(0.25)
    return not win32gui.IsWindow(h) or not win32gui.IsWindowVisible(h)


def cleanup_add(h=0):
    """关掉残留的申请框/添加朋友窗口（等同取消）。"""
    m = L.find_main()
    n = 0
    for _ in range(3):
        w = _win_by_title(m, ['申请添加朋友', '添加朋友']) if m else 0
        if not w:
            break
        win32gui.PostMessage(w, win32con.WM_CLOSE, 0, 0); n += 1; time.sleep(0.4)
    return n


def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    cmd = sys.argv[1]
    b = lambda x: base64.b64decode(x).decode('utf-8')
    if cmd == 'scan':
        r = scan()
        conf = load_conf()
        for row in r.get('rows', []):
            row['kind'] = classify(row, conf)
        print(json.dumps(r, ensure_ascii=False))
    elif cmd == 'loop':
        loop(float(sys.argv[2]) if len(sys.argv) > 2 else 4.0)
    elif cmd == 'send':
        print(json.dumps(send(b(sys.argv[2]), b(sys.argv[3]), dry='--dry' in sys.argv, group='--group-ok' in sys.argv), ensure_ascii=False))
    elif cmd == 'read':
        print(json.dumps(read_chat(b(sys.argv[2])), ensure_ascii=False))
    elif cmd == 'addfriend':
        kw = b(sys.argv[2]); msg = b(sys.argv[3])
        remark = b(sys.argv[4]) if len(sys.argv) > 4 and not sys.argv[4].startswith('--') else ''
        stage = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('--stage=')), 'send')
        try:
            r = add_friend(kw, msg, remark, dry='--dry' in sys.argv, stage=stage)
        except Exception as e:            # 中途崩了（窗口句柄失效等）：关掉自己打开的申请框/添加朋友窗口，明确报没发送（12-09）
            log('addfriend error', traceback.format_exc())
            n = 0
            try:
                n = cleanup_add()
            except Exception:
                pass
            r = {'ok': False, 'sent': False, 'msg': '加好友中途出错（%s），已关掉 %d 个申请框/添加朋友窗口，没有发送' % (e, n)}
        print(json.dumps(r, ensure_ascii=False))
    elif cmd == 'dlgclosed':              # wx（mini）在 pcctl 点完确定后查申请框关了没
        print(json.dumps({'closed': dlg_closed(int(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 6.0)}))
    elif cmd == 'cleanupadd':
        print(json.dumps({'closed_windows': cleanup_add()}))
    elif cmd == 'show':
        h = L.find_main()
        print(json.dumps({'ok': bool(h and unhide(h, activate=True))}))
    elif cmd == 'hide':
        h = L.find_main()
        r = scan(h)
        if r.get('status') == 'closed':
            reopen_from_tray(h)
        else:
            hide_offscreen(h)
        print(json.dumps({'ok': True}))
    elif cmd == 'shot':
        h = L.find_main(); L.capture(h).save(os.path.join(HERE, 'shot.png')); print(os.path.join(HERE, 'shot.png'))
    else:
        print(__doc__)


if __name__ == '__main__':
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        main()
    except Exception:
        log('fatal', traceback.format_exc())
        raise
