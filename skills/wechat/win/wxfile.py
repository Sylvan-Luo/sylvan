# -*- coding: utf-8 -*-
"""wxfile — 给某个私聊发送一个文件（复用 wxagent 的开会话逻辑；剪贴板 CF_HDROP + Ctrl+V 粘贴附件）。
用法: python wxfile.py <b64名字> <b64文件路径> [--send]
不带 --send：只打开会话、粘贴文件、截图（last_file.png）、不发送。
"""
import sys, os, time, struct, base64, json
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wxagent as A
import wxlib as L
import win32clipboard, win32con, win32gui


def set_clipboard_files(paths):
    L.save_clip()       # 先存下老板原来的剪贴板，发完 restore_fg 放回去
    files = ''.join(os.path.normpath(p) + '\0' for p in paths) + '\0'
    data = struct.pack('<IiiII', 20, 0, 0, 0, 1) + files.encode('utf-16-le')
    last = None
    for _ in range(8):                  # 和 wxlib.set_clip 同一套：打开不了/写失败就等一下重试（12-09）
        if not L._open_clip():
            last = '剪贴板一直被别的程序占着'; continue
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_HDROP, data)
            return
        except Exception as e:
            last = repr(e); time.sleep(0.2)
        finally:
            L._close_clip()
    raise RuntimeError('往剪贴板放文件失败：%s' % last)


def main():
    name = base64.b64decode(sys.argv[1]).decode('utf-8')
    path = base64.b64decode(sys.argv[2]).decode('utf-8')
    do_send = '--send' in sys.argv
    if not os.path.isfile(path):
        print(json.dumps({'ok': False, 'msg': '文件不存在: ' + path}, ensure_ascii=False)); return
    ok, msg, h, prev = A.open_chat(name)
    if not ok:
        A.restore_fg(prev)
        print(json.dumps({'ok': False, 'msg': msg}, ensure_ascii=False)); return
    try:
        s = L.dpi_scale(h)
        l, t, r, b = win32gui.GetWindowRect(h)
        img = L.capture(h); lay = A.Layout(img, s)
        ix = l + (lay.list_right + lay.W) / 2
        iy = t + lay.H - 90 * s
        L.click(ix, iy); time.sleep(0.25)
        L.key(win32con.VK_CONTROL, ord('A')); time.sleep(0.1)   # 清空输入框（含之前可能残留的附件）
        L.key(win32con.VK_DELETE); time.sleep(0.15)
        set_clipboard_files([path])
        L.key(win32con.VK_CONTROL, ord('V')); time.sleep(2.2)   # 等附件卡片出现
        L.capture(h).save(os.path.join(HERE, 'last_file.png'))
        if not do_send:
            print(json.dumps({'ok': True, 'staged': True, 'to': msg,
                              'msg': '已粘贴文件(未发送): ' + os.path.basename(path)}, ensure_ascii=False))
            return
        L.key(win32con.VK_RETURN); time.sleep(1.4)
        L.capture(h).save(os.path.join(HERE, 'last_file.png'))
        print(json.dumps({'ok': True, 'sent': True, 'to': msg,
                          'msg': '已发送文件: ' + os.path.basename(path)}, ensure_ascii=False))
    finally:
        A.restore_fg(prev)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    main()
