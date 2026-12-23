# wxlib — 微信 4.x（Weixin.exe）窗口截图 / OCR / 键鼠 的底层工具（在用户 Windows 电脑上运行）
import ctypes, time, re
from ctypes import wintypes
import numpy as np
import win32gui, win32ui, win32con, win32clipboard, win32process, win32api
from PIL import Image
import wxacct

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()


def find_main():
    """微信主窗口句柄（类名 Qt…QWindowIcon、标题 微信/Weixin）。找不到返回 0。
    双开（12-23）：只认当前指定的号（--acct，默认 1=主号）所在进程的窗口，绝不取“第一个微信窗口”。"""
    want = wxacct.window_pid()
    if not want:
        return 0
    res = []
    def cb(h, _):
        try:
            c = win32gui.GetClassName(h)
            if win32gui.GetWindowText(h) in ('微信', 'Weixin', 'WeChat') and c.startswith(('Qt', 'mmui')) \
                    and 'ToolSaveBits' not in c and 'Tray' not in c:
                _, pid = win32process.GetWindowThreadProcessId(h)
                if pid == want:
                    res.append(h)
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    vis = [h for h in res if win32gui.IsWindowVisible(h)]
    return (vis or res or [0])[0]


def dpi_scale(h):
    try:
        return user32.GetDpiForWindow(h) / 96.0
    except Exception:
        return 1.0


def capture(h):
    """PrintWindow 截整个窗口（被遮挡也能截；最小化/隐藏时截不到）。返回 RGB PIL.Image。"""
    l, t, r, b = win32gui.GetWindowRect(h)
    w, hh = r - l, b - t
    hdc = win32gui.GetWindowDC(h)
    dc = win32ui.CreateDCFromHandle(hdc)
    mdc = dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(dc, w, hh)
    mdc.SelectObject(bmp)
    user32.PrintWindow(h, mdc.GetSafeHdc(), 2)
    info = bmp.GetInfo()
    img = Image.frombuffer('RGB', (info['bmWidth'], info['bmHeight']), bmp.GetBitmapBits(True), 'raw', 'BGRX', 0, 1)
    win32gui.DeleteObject(bmp.GetHandle()); mdc.DeleteDC(); dc.DeleteDC(); win32gui.ReleaseDC(h, hdc)
    return img


_ENG = None


def engine():
    global _ENG
    if _ENG is None:
        from rapidocr_onnxruntime import RapidOCR
        _ENG = RapidOCR()
    return _ENG


def ocr(img, box=None, up=1):
    """检测+识别（RapidOCR）。box=(x0,y0,x1,y1)。返回 [(x,y,w,h,text)]，坐标是原图坐标。约 1~3 秒。"""
    ox = oy = 0
    if box:
        box = tuple(int(v) for v in box)
        img = img.crop(box); ox, oy = box[0], box[1]
    if up != 1:
        img = img.resize((int(img.width * up), int(img.height * up)), Image.LANCZOS)
    res, _ = engine()(np.asarray(img.convert('RGB')))
    out = []
    for b, t, sc in res or []:
        xs = [p[0] for p in b]; ys = [p[1] for p in b]
        out.append((ox + min(xs) / up, oy + min(ys) / up, (max(xs) - min(xs)) / up, (max(ys) - min(ys)) / up, t.replace('\u3000', ' ')))
    return out


_REC_CACHE = {}


def rec_line(img, box):
    """只识别一行字（不做检测，约 20 毫秒），结果按像素内容缓存。返回 (文字, 置信度)。"""
    box = tuple(int(v) for v in box)
    c = img.crop(box)
    key = hash(c.tobytes())
    if key in _REC_CACHE:
        return _REC_CACHE[key]
    a = np.asarray(c.convert('RGB'))
    if a.size == 0 or np.ptp(a) < 25:
        r = ('', 1.0)
    else:
        res, _ = engine()(a, use_det=False, use_cls=False)
        r = (res[0][0].replace('\u3000', ' ').strip(), float(res[0][1])) if res else ('', 0.0)
    if len(_REC_CACHE) > 3000:
        _REC_CACHE.clear()
    _REC_CACHE[key] = r
    return r


# ---------- 键鼠 ----------
_SAVED = None   # 第一次往剪贴板里放东西前，先存下老板原来剪贴板里的文字/图片；restore_clip() 放回去


_CLIP_HWND = None


def _clip_hwnd():
    """剪贴板要用本进程的一个真窗口打开：OpenClipboard(NULL) 时 EmptyClipboard 会把所有者设成 NULL，
    接着 SetClipboardData 就报“句柄无效”(6)（微软文档写明的行为，12-09 加好友连续失败就是这个）。建一个隐藏的 message-only 窗口专门用。"""
    global _CLIP_HWND
    if not _CLIP_HWND:
        try:
            _CLIP_HWND = win32gui.CreateWindowEx(0, 'STATIC', 'claude-clip', 0, 0, 0, 0, 0, -3, 0, 0, None)   # HWND_MESSAGE
        except Exception:
            _CLIP_HWND = 0
    return _CLIP_HWND


def _open_clip(tries=20):
    """打开剪贴板；被别的程序占着时等 100–300ms 重试。打不开返回 False（调用者不能再往下写，否则会报“句柄无效”）。"""
    import random
    for i in range(tries):
        try:
            win32clipboard.OpenClipboard(_clip_hwnd() or None)
            return True
        except Exception:
            time.sleep(0.1 + random.random() * 0.2)
    return False


def _close_clip():
    try:
        win32clipboard.CloseClipboard()
    except Exception:
        pass


def save_clip():
    """记下老板剪贴板里原来的东西（文字、图片、HTML、复制的文件）。restore_clip 放回去；什么都没记到就清空，
    保证我们放进去的名字/消息/文件不会留在剪贴板里（12-21）。"""
    global _SAVED
    if _SAVED is not None:
        return
    _SAVED = {}
    if not _open_clip():
        return
    try:
        html = win32clipboard.RegisterClipboardFormat('HTML Format')
        for f in (win32clipboard.CF_UNICODETEXT, win32clipboard.CF_DIB, html, win32con.CF_HDROP):
            try:
                if win32clipboard.IsClipboardFormatAvailable(f):
                    _SAVED[f] = win32clipboard.GetClipboardData(f)
            except Exception:
                pass
    finally:
        _close_clip()


def hdrop_bytes(paths):
    """CF_HDROP 的 DROPFILES 结构（Unicode 文件名列表）。"""
    import struct
    files = ''.join(str(p) + '\0' for p in paths) + '\0'
    return struct.pack('<IiiII', 20, 0, 0, 0, 1) + files.encode('utf-16-le')


def restore_clip():
    global _SAVED
    saved, _SAVED = _SAVED, None
    if saved is None:
        return                          # 这次没动过剪贴板
    for _ in range(5):
        if not _open_clip():
            return                      # 实在打不开就算了，不影响主流程
        try:
            win32clipboard.EmptyClipboard()     # 原来是空的/没记到：清空就是还原
            for f, v in saved.items():
                try:
                    if f == win32clipboard.CF_UNICODETEXT:
                        win32clipboard.SetClipboardText(v, f)      # 同上：纯数字文字不能走 SetClipboardData
                    elif f == win32con.CF_HDROP:
                        win32clipboard.SetClipboardData(f, hdrop_bytes(v))
                    else:
                        win32clipboard.SetClipboardData(f, v)
                except Exception:
                    pass
            return
        except Exception:
            time.sleep(0.2)
        finally:
            _close_clip()


def set_clip(text):
    """把文字放进剪贴板（CF_UNICODETEXT）。每次都 OpenClipboard→EmptyClipboard→SetClipboardData→CloseClipboard，
    再读回来核对；剪贴板被别的程序占着/写失败就等一下重试，最多 8 次；仍不行抛出明确的错误。（12-09 修“句柄无效”）"""
    save_clip()
    last = None
    for _ in range(8):
        if not _open_clip():
            last = '剪贴板一直被别的程序占着'; continue
        try:
            win32clipboard.EmptyClipboard()
            # 不用 SetClipboardData：pywin32 会把纯数字字符串（手机号！）当成句柄号，报“句柄无效”(6)。SetClipboardText 正确处理（12-09）
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        except Exception as e:
            last = repr(e)
            _close_clip(); time.sleep(0.2); continue
        _close_clip()
        if get_clip() == text:
            return True
        last = '写进去后读回来不一致'
        time.sleep(0.2)
    raise RuntimeError('往剪贴板放文字失败：%s' % last)


def get_clip():
    if not _open_clip(10):
        return None
    try:
        return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
    except Exception:
        return None
    finally:
        _close_clip()


def key(*vks, up_delay=0.03):
    """按下一组键（组合键），再倒序松开。"""
    for v in vks:
        win32api.keybd_event(v, 0, 0, 0); time.sleep(0.02)
    time.sleep(up_delay)
    for v in reversed(vks):
        win32api.keybd_event(v, 0, win32con.KEYEVENTF_KEYUP, 0); time.sleep(0.02)


def click(x, y):
    user32.SetCursorPos(int(x), int(y)); time.sleep(0.05)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0); time.sleep(0.04)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)


def same_proc(a, b):
    try:
        return win32process.GetWindowThreadProcessId(a)[1] == win32process.GetWindowThreadProcessId(b)[1]
    except Exception:
        return False


def fg_is(h):
    """前台窗口是不是 h（或和 h 同进程的窗口，例如微信的搜索弹窗）。"""
    f = win32gui.GetForegroundWindow()
    return bool(f) and (f == h or same_proc(f, h))


def point_owner(x, y):
    """屏幕点 (x, y) 处最上层的顶层窗口句柄（点下去会落在谁身上）。"""
    try:
        w = win32gui.WindowFromPoint((int(x), int(y)))
        return user32.GetAncestor(w, 2) or w          # GA_ROOT
    except Exception:
        return 0


def click_in(h, x, y):
    """只有 (x, y) 确实落在和 h 同进程的窗口上才点；否则不点、返回 False（12-21：防止点到会话台等别的窗口）。"""
    o = point_owner(x, y)
    if not o or not same_proc(o, h):
        return False
    click(x, y)
    return True


def activate(h):
    if win32gui.IsIconic(h):
        win32gui.ShowWindow(h, win32con.SW_RESTORE)
    else:
        win32gui.ShowWindow(h, win32con.SW_SHOW)
    for _ in range(3):
        key(win32con.VK_MENU)          # Alt 轻按一下，绕过前台锁
        try:
            win32gui.SetForegroundWindow(h)
        except Exception:
            pass
        time.sleep(0.25)
        if win32gui.GetForegroundWindow() == h:
            return True
    return win32gui.GetForegroundWindow() == h


def rec_badge(img, box):
    """红底白字的未读数：转灰度反色、放大 3 倍再识别。返回整数或 None。"""
    from PIL import ImageOps
    box = tuple(int(v) for v in box)
    c = img.crop(box)
    key = ('badge', hash(c.tobytes()))
    if key not in _REC_CACHE:
        g = ImageOps.invert(c.convert('L')).convert('RGB').resize((c.width * 3, c.height * 3), Image.LANCZOS)
        res, _ = engine()(np.asarray(g), use_det=False, use_cls=False)
        d = re.sub(r'\D', '', res[0][0]) if res else ''
        _REC_CACHE[key] = int(d) if d else None
    return _REC_CACHE[key]
