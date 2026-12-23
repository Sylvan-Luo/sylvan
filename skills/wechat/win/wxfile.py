# -*- coding: utf-8 -*-
"""wxfile — 给某个私聊发送一个文件（复用 wxagent 的开会话逻辑；剪贴板 CF_HDROP + Ctrl+V 粘贴附件）。
用法: python wxfile.py <b64名字> <b64文件路径> [--send]
不带 --send：只打开会话、试粘贴文件、截图（last_file.png）后清空输入框，不发送。
名字可写 文件传输助手 / filehelper。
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
    group = '--group-ok' in sys.argv      # 白名单群（12-22）：由 mini 上的 wx 在名字属于 group-allow.txt 且数据库确认是群时传入
    if not os.path.isfile(path):
        print(json.dumps({'ok': False, 'msg': '文件不存在: ' + path}, ensure_ascii=False)); return
    name = A.canon_name(name)
    ok, msg, h, prev = A.open_chat(name, group=group)
    if not ok:
        A.restore_fg(prev)
        print(json.dumps({'ok': False, 'msg': msg}, ensure_ascii=False)); return
    # 顺序（12-21）：打开聊天并核对标题 → 点输入框 → 再核一次 → 清空输入框 → 粘贴文件 → 回车前再核一次 → 回车。
    # 任何一步对不上都不粘贴 / 不按回车，清空输入框，剪贴板还原（原来空的就清空）。
    try:
        s = L.dpi_scale(h)
        l, t, r, b = win32gui.GetWindowRect(h)
        img = L.capture(h); lay = A.Layout(img, s)
        ix = l + (lay.list_right + lay.W) / 2
        iy = t + lay.H - 90 * s
        if not L.click_in(h, ix, iy):
            print(json.dumps({'ok': False, 'msg': '输入框位置被别的窗口挡住了，没有点、没有粘贴'}, ensure_ascii=False)); return
        time.sleep(0.25)
        why = A.recheck(h, name, '粘贴前复核', group)
        if why:
            print(json.dumps({'ok': False, 'msg': why + '（没有粘贴、没有发送）'}, ensure_ascii=False)); return
        L.key(win32con.VK_CONTROL, ord('A')); time.sleep(0.1)   # 清空输入框（含之前可能残留的附件）
        L.key(win32con.VK_DELETE); time.sleep(0.15)
        set_clipboard_files([path])
        L.key(win32con.VK_CONTROL, ord('V')); time.sleep(2.2)   # 等附件卡片出现
        L.capture(h).save(os.path.join(HERE, 'last_file%s.png' % A.SFX))
        if not do_send:
            A.abort_input(h)
            print(json.dumps({'ok': True, 'staged': True, 'to': msg,
                              'msg': '已在「%s」试粘贴文件并清空（未发送）: %s' % (msg, os.path.basename(path))}, ensure_ascii=False))
            return
        why = A.recheck(h, name, '发送前复核', group)
        if why:
            cleared = A.abort_input(h)
            print(json.dumps({'ok': False, 'sent': False, 'msg': why + '（没有按回车；输入框%s，剪贴板已还原）' % ('已清空' if cleared else '因微信不在前台没去清，请看一眼')}, ensure_ascii=False))
            return
        L.key(win32con.VK_RETURN); time.sleep(1.4)
        L.capture(h).save(os.path.join(HERE, 'last_file%s.png' % A.SFX))
        print(json.dumps({'ok': True, 'sent': True, 'to': msg,
                          'msg': '已发送文件给「%s」: %s' % (msg, os.path.basename(path))}, ensure_ascii=False))
    except Exception as e:
        try:
            A.abort_input(h)
        except Exception:
            pass
        print(json.dumps({'ok': False, 'sent': False, 'msg': '发送文件中途出错（%s），已清空输入框，没有按回车' % e}, ensure_ascii=False))
    finally:
        A.restore_fg(prev)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    main()
