# -*- coding: utf-8 -*-
"""把专用 Chrome 某个标签页面上显示的 API Key（sk-…）直接写进 Windows 凭据管理器，Key 不打印、不落文件。
用法：python keyxfer.py <标签ID前缀> [凭据名=callcue-dashscope]
只输出：找到几个 sk- 串、是否写入成功、Key 长度。"""
import ctypes, json, sys, urllib.request
from ctypes import wintypes

class CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

def write_cred(target, user, secret):
    blob = secret.encode("utf-16-le")
    buf = ctypes.create_string_buffer(blob, len(blob))
    c = CREDENTIAL(Type=1, TargetName=target, CredentialBlobSize=len(blob),
                   CredentialBlob=ctypes.cast(buf, ctypes.c_void_p), Persist=2, UserName=user)
    return bool(ctypes.windll.advapi32.CredWriteW(ctypes.byref(c), 0))

JS = r"""(() => { const ds = [...document.querySelectorAll('[role=dialog]')].filter(d => /API/.test(d.innerText) && /sk-/.test(d.innerText));
  const t = (ds.length ? ds : [document.body]).map(d => d.innerText).join('\n');
  const m = (t.match(/sk-[A-Za-z0-9._\-]{20,}/g) || []).filter(k => !k.includes('*'));
  return JSON.stringify([...new Set(m)]); })()"""

def main():
    prefix = sys.argv[1].upper(); target = sys.argv[2] if len(sys.argv) > 2 else "callcue-dashscope"
    import websocket
    tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9222/json"))
    tab = next((t for t in tabs if t.get("id", "").upper().startswith(prefix)), None)
    if not tab:
        print("没找到标签", prefix); return 2
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], suppress_origin=True, timeout=10)
    ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": JS, "returnByValue": True}}))
    while True:
        r = json.loads(ws.recv())
        if r.get("id") == 1: break
    ws.close()
    keys = json.loads(r["result"]["result"]["value"])
    print("页面上找到 sk- 串：%d 个" % len(keys))
    if len(keys) != 1:
        print("不是正好 1 个，不写入"); return 3
    ok = write_cred(target, "dashscope", keys[0])
    print("写入凭据 %s：%s，长度 %d" % (target, "成功" if ok else "失败", len(keys[0])))
    keys = None
    return 0 if ok else 4

if __name__ == "__main__":
    sys.exit(main())
