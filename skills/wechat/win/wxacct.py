# -*- coding: utf-8 -*-
"""wxacct — 分清电脑上同时登录的几个微信号（12-23，双开）。wx / wxr 共用，运行在用户 Windows 电脑上。

认号办法：某个号的数据库（message_0.db 等）正被哪个 Weixin.exe 打开着（Windows 重启管理器查询，只读、不要管理员），
那个进程的窗口就是这个号的。不看标题、不看“第一个窗口”、不看“最近有消息的目录”。
号码表 %LOCALAPPDATA%\\ClaudeWx\\accounts.json：{"1": "wxid_…（主号）", "2": "wxid_…"}。命令行 --acct N 指定，不写就是 1。
"""
import sys, os, glob, json, time, ctypes
from ctypes import wintypes

STORE = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'ClaudeWx')


def _pop_acct():
    """取出并去掉命令行里的 --acct N / --acct=N（这样原来按位置取参数的代码不用改）。"""
    v = os.environ.get('WX_ACCT') or '1'
    for i, a in enumerate(sys.argv):
        if a.startswith('--acct='):
            v = a.split('=', 1)[1]; del sys.argv[i]; break
        if a == '--acct':
            if i + 1 >= len(sys.argv):
                raise SystemExit(json.dumps({'ok': False, 'msg': '--acct 后面要写号码（1 或 2）'}, ensure_ascii=False))
            v = sys.argv[i + 1]; del sys.argv[i:i + 2]; break
    return v


ACCT = _pop_acct()


def accounts():
    try:
        with open(os.path.join(STORE, 'accounts.json'), encoding='utf-8-sig') as f:
            return json.load(f)
    except Exception:
        return {}


def data_roots():
    """所有候选的 xwechat_files 目录。"""
    cands = []
    for f in glob.glob(os.path.join(os.environ.get('APPDATA', ''), 'Tencent', 'xwechat', 'config', '*.ini')):
        try:
            v = open(f, encoding='utf-8', errors='ignore').read().strip().strip('\x00').strip()
            if v:
                cands.append(os.path.join(v, 'xwechat_files'))
        except Exception:
            pass
    cands.append(os.path.join(os.environ.get('USERPROFILE', os.path.expanduser('~')), 'Documents', 'xwechat_files'))
    for drv in ('C:', 'D:', 'E:', 'F:'):
        cands.append(drv + r'\Tencent\WeChat\xwechat_files')
    seen = []
    for c in cands:
        c = os.path.normpath(c)
        if c not in seen and os.path.isdir(c):
            seen.append(c)
    return seen


def _msgdb(d):
    return os.path.join(d, 'db_storage', 'message', 'message_0.db')


def all_dirs():
    return [d for r in data_roots() for d in glob.glob(os.path.join(r, 'wxid_*')) if os.path.isfile(_msgdb(d))]


def account_dir(acct=None):
    """这个号的数据目录。号码表里没有 / 目录不在就明确报错，绝不拿别的号顶替。"""
    acct = str(acct or ACCT)
    w = accounts().get(acct)
    if not w:
        raise SystemExit(json.dumps({'ok': False, 'msg': '号码表里没有 %s 号微信（accounts.json）' % acct}, ensure_ascii=False))
    ds = [d for d in all_dirs() if os.path.basename(d) == w or os.path.basename(d).startswith(w + '_')]
    if not ds:
        raise SystemExit(json.dumps({'ok': False, 'msg': '没找到 %s 号微信的数据目录' % acct}, ensure_ascii=False))
    return max(ds, key=lambda d: os.path.getmtime(_msgdb(d)))


# ---------------- 进程 ----------------
class _PE(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('pid', wintypes.DWORD),
                ('heap', ctypes.c_size_t), ('mod', wintypes.DWORD), ('threads', wintypes.DWORD),
                ('ppid', wintypes.DWORD), ('pri', wintypes.LONG), ('flags', wintypes.DWORD), ('exe', wintypes.WCHAR * 260)]


def main_pids():
    """各个微信主进程（父进程不是 Weixin.exe 的那些；OCR、播放器等子进程不算）。"""
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    s = k.CreateToolhelp32Snapshot(2, 0)
    e = _PE(); e.dwSize = ctypes.sizeof(_PE); wx = {}
    ok = k.Process32FirstW(s, ctypes.byref(e))
    while ok:
        if e.exe.lower() == 'weixin.exe':
            wx[e.pid] = e.ppid
        ok = k.Process32NextW(s, ctypes.byref(e))
    k.CloseHandle(s)
    return sorted(p for p, pp in wx.items() if pp not in wx)


class _UP(ctypes.Structure):
    _fields_ = [('pid', wintypes.DWORD), ('t', wintypes.FILETIME)]


class _PI(ctypes.Structure):
    _fields_ = [('p', _UP), ('app', wintypes.WCHAR * 256), ('svc', wintypes.WCHAR * 64), ('type', ctypes.c_int),
                ('status', wintypes.ULONG), ('ts', wintypes.DWORD), ('restartable', wintypes.BOOL)]


def file_pids(path):
    """哪些进程正打开着这个文件。只调用查询接口。查询失败返回 None。"""
    rm = ctypes.WinDLL('rstrtmgr')
    h = wintypes.DWORD()
    if rm.RmStartSession(ctypes.byref(h), 0, ctypes.create_unicode_buffer(64)):
        return None
    try:
        arr = (wintypes.LPCWSTR * 1)(path)
        if rm.RmRegisterResources(h, 1, arr, 0, None, 0, None):
            return None
        need = wintypes.UINT(); n = wintypes.UINT(32); why = wintypes.DWORD(); a = (_PI * 32)()
        if rm.RmGetList(h, ctypes.byref(need), ctypes.byref(n), a, ctypes.byref(why)):
            return None
        return [a[i].p.pid for i in range(n.value)]
    finally:
        rm.RmEndSession(h)


def dir_pid(d, mains=None):
    """打开着这个数据目录的微信主进程；没有、查不出或不止一个都返回 0。"""
    mains = main_pids() if mains is None else mains
    hit = set()
    for rel in ('message/message_0.db', 'session/session.db', 'contact/contact.db'):
        f = os.path.join(d, 'db_storage', *rel.split('/'))
        if os.path.isfile(f):
            hit |= set(file_pids(f) or []) & set(mains)
    return hit.pop() if len(hit) == 1 else 0


_CACHE = {}


def acct_pid(acct=None, fresh=False):
    """这个号现在登录在哪个微信主进程；没登录返回 0。结果缓存 20 秒，发送前核对用 fresh=True。"""
    acct = str(acct or ACCT)
    c = _CACHE.get(acct)
    if c and not fresh and time.time() - c[0] < 20:
        return c[1]
    try:
        p = dir_pid(account_dir(acct))
    except SystemExit:
        p = 0
    _CACHE[acct] = (time.time(), p)
    return p


def window_pid(acct=None):
    """取窗口用：这个号的进程。它没登录、而电脑上只有一个微信进程且没登别的号（停在登录界面）时，
    主号沿用以前的行为（返回那个进程）；其他情况返回 0（宁可说找不到，也不拿别的号的窗口）。"""
    acct = str(acct or ACCT)
    p = acct_pid(acct)
    if p or acct != '1':
        return p
    c = _CACHE.get('only')
    if c and time.time() - c[0] < 20:
        return c[1]
    ms = main_pids(); r = 0
    if len(ms) == 1 and not any(dir_pid(d, ms) for d in all_dirs()):
        r = ms[0]
    _CACHE['only'] = (time.time(), r)
    return r


def window_ok(h, acct=None):
    """发送前核对：窗口 h 现在确实属于这个号。返回 None 表示通过，否则是原因。查不出也算不通过。"""
    acct = str(acct or ACCT)
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
    p = acct_pid(acct, fresh=True)
    if not p:
        return '%s 号微信没登录，或查不出是哪个窗口' % acct
    if pid.value != p:
        return '这个窗口不是 %s 号微信的' % acct
    return None


if __name__ == '__main__':
    ms = main_pids()
    print(json.dumps({'ok': True, 'mains': ms, 'accounts': {k: acct_pid(k) for k in accounts()},
                      'dirs': {os.path.basename(d): dir_pid(d, ms) for d in all_dirs()}}, ensure_ascii=False))
