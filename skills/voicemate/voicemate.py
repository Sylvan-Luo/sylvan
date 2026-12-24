# -*- coding: utf-8 -*-
"""voicemate 语音助理（笔记本端，放在 %LOCALAPPDATA%\\callcue 里和 callcue.py 一起，复用它的采音/识别/连 mini）。
麦克风 → 阿里云实时识别 → mini 大脑（assistant 模式，常驻 Claude）→ 阿里云 CosyVoice 流式合成 → 播放；老板一开口就停。
pythonw voicemate.py            开窗口
python  voicemate.py --file x.wav   测试：把 wav 当麦克风喂进去，不出声，打印识别、回复和延迟
"""
import json, os, queue, re, sys, threading, time, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import callcue as cc
from callcue import CONF, logf, read_cred, BrainLink, AliyunASR, capture

VOICE = os.environ.get("VOICEMATE_VOICE", "longanwen_v3")
TTS_SR = 24000
TTS_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CONF["silence"] = 0.5                     # 停顿 0.5 秒算说完一句
DRY = "--dry" in sys.argv                # 体检：窗口隐藏、不开麦克风，20 秒后退出
REC_DIR = os.path.join(os.path.expanduser("~"), "Documents", "voicemate记录")

class TTSStream:
    """一段回复一条 CosyVoice 流：feed() 边生成边送字，音频块交给 on_audio。cancel() 立即放弃。"""
    def __init__(self, key, on_audio, on_first=None):
        import websocket
        self.on_audio, self.on_first, self.dead, self.tid = on_audio, on_first, False, uuid.uuid4().hex
        self.ws = websocket.create_connection(TTS_URL, header=["Authorization: bearer " + key], timeout=10)
        self._send("run-task", {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer", "model": "cosyvoice-v3-flash",
                                "parameters": {"text_type": "PlainText", "voice": VOICE, "format": "pcm", "sample_rate": TTS_SR},
                                "input": {}})
        ev = json.loads(self.ws.recv())
        if ev["header"].get("event") != "task-started":
            raise RuntimeError(ev["header"].get("error_message") or "tts start failed")
        self.ws.settimeout(None); self.born = time.time()
        threading.Thread(target=self._recv, daemon=True).start()

    def _send(self, action, payload):
        self.ws.send(json.dumps({"header": {"action": action, "task_id": self.tid, "streaming": "duplex"}, "payload": payload}))

    def feed(self, text):
        if text and not self.dead:
            try: self._send("continue-task", {"input": {"text": text}})
            except Exception: self.dead = True

    def finish(self):
        if not self.dead:
            try: self._send("finish-task", {"input": {}})
            except Exception: pass

    def _recv(self):
        first = True
        try:
            while not self.dead:
                m = self.ws.recv()
                if isinstance(m, bytes):
                    if first and self.on_first: self.on_first(); first = False
                    self.on_audio(m)
                else:
                    e = json.loads(m)["header"].get("event")
                    if e in ("task-finished", "task-failed"):
                        if e == "task-failed": logf("tts failed", m[:200])
                        break
        except Exception as e:
            if not self.dead: logf("tts recv", repr(e))
        finally:
            self.close()

    def cancel(self):
        self.dead = True; self.close()

    def close(self):
        try: self.ws.close()
        except Exception: pass

class Player:
    """把 PCM 块放进队列，后台线程用默认扬声器播放；stop() 清空队列、马上静音。"""
    def __init__(self, mute=False):
        self.q, self.mute, self.gen, self.last_audio = queue.Queue(), mute, 0, 0.0
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def playing(self):
        return not self.q.empty() or time.time() - self.last_audio < 0.4

    def put(self, gen, pcm):
        if gen == self.gen: self.q.put((gen, pcm))

    def stop(self):
        self.gen += 1
        with self.q.mutex: self.q.queue.clear()

    def _run(self):
        import numpy as np, ctypes
        if self.mute:
            while True:
                g, pcm = self.q.get(); self.last_audio = time.time()
        import soundcard as sc
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        while True:
            try:
                spk = sc.default_speaker(); logf("voicemate 播放设备", spk.name)
                with spk.player(samplerate=TTS_SR, channels=1, blocksize=1200) as p:
                    while True:
                        g, pcm = self.q.get()
                        if g != self.gen: continue
                        a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
                        for i in range(0, len(a), 1200):            # 50ms 一片，打断时最多再响 50ms
                            if g != self.gen: break
                            p.play(a[i:i + 1200]); self.last_audio = time.time()
            except Exception as e:
                logf("player", repr(e)); time.sleep(1)

# ---------------- 声纹（全部在笔记本本地：模型、计算、登记的声纹都不出这台电脑） ----------------
VP_FILE = os.environ.get("VOICEMATE_VP") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "callcue", "voiceprints.json")
SPK_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "campplus_zh.onnx")
OWNER, HI, LO = "老板", 0.60, 0.55        # ≥0.60 认定是此人（老板 12-23 指示，原 0.70）；0.55–0.60 认不准（只对老板）；以下当陌生人
ENROLL_TEXT = ["今天是十二月二十三号，我在用语音助理小安。", "请帮我看一下总控台有没有要我拍板的请示。",
               "把桌面上课程作业文件夹里的报告打开给我看看。", "量化组和期末组最近的进展，用两三句话说给我听。",
               "这段话只用来登记我的声纹，只存在这台笔记本上。", "一二三四五六七八九十，春夏秋冬，东南西北。"]

class Speakers:
    def __init__(self):
        self.ex, self.lock = None, threading.Lock()
        try: self.prints = json.load(open(VP_FILE, encoding="utf-8"))
        except Exception: self.prints = {}
        threading.Thread(target=self._init, daemon=True).start()

    def _init(self):
        try:
            import sherpa_onnx
            self.ex = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=SPK_MODEL, num_threads=2))
        except Exception as e:
            logf("声纹模型加载失败", repr(e))

    def save(self):
        tmp = VP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump(self.prints, f, ensure_ascii=False)
        os.replace(tmp, VP_FILE)

    def emb(self, a):
        import numpy as np
        with self.lock:
            st = self.ex.create_stream(); st.accept_waveform(16000, np.asarray(a, np.float32)); st.input_finished()
            v = np.array(self.ex.compute(st))
        return v / (np.linalg.norm(v) + 1e-9)

    def identify(self, a):
        import numpy as np
        if not self.prints: return {"level": "unenrolled"}
        owner_missing = OWNER not in self.prints       # 老板没登记：认出是已登记的别人按那个人处理，认不出的按老板处理（组长 12-23）
        if self.ex is None or len(a) < 16000 * 0.6:
            return {"level": "unenrolled"} if owner_missing else {"level": "stranger", "name": "没认出", "score": None}
        v = self.emb(a)
        best, sc = max(((n, max(float(v @ np.array(e)) for e in self.embs(p))) for n, p in self.prints.items()), key=lambda x: x[1])
        if owner_missing:
            return {"level": "known", "name": best, "score": round(sc, 2)} if sc >= HI else {"level": "unenrolled", "score": round(sc, 2)}
        lv = ("boss" if best == OWNER else "known") if sc >= HI else ("maybe" if best == OWNER and sc >= LO else "stranger")
        return {"level": lv, "name": best if lv != "stranger" else "陌生人", "score": round(sc, 2)}

    def enroll(self, name, a):
        """把 20–30 秒录音切成 3 秒一段（有声音的段），各算声纹取平均。返回 (段数, 各段和平均的最低相似度)。"""
        import numpy as np
        a = np.asarray(a, np.float32); segs = []
        for i in range(0, len(a) - 48000 + 1, 24000):
            seg = a[i:i + 48000]
            if float(np.sqrt(np.mean(seg * seg))) > 0.006: segs.append(self.emb(seg))
        if len(segs) < 4: raise RuntimeError("有效录音太短（%d 段），请靠近麦克风再念一遍" % len(segs))
        m = np.mean(segs, 0); m = m / np.linalg.norm(m)
        # 同一个人可以登记多份（不同状态、不同环境），识别时取各份里最高的相似度；最多留 8 份，超了去掉最早的
        old = self.prints.get(name) or {}
        lst = (old.get("embs") or ([old["emb"]] if old.get("emb") else [])) + [[round(float(x), 6) for x in m]]
        ts = (old.get("ts") or ([old["t"]] if old.get("t") else [])) + [time.strftime("%Y-%m-%d %H:%M")]
        self.prints[name] = {"embs": lst[-8:], "ts": ts[-8:], "t": ts[-1]}
        self.save()
        return len(segs), min(float(e @ m) for e in segs)

    @staticmethod
    def embs(p):
        return p.get("embs") or ([p["emb"]] if p.get("emb") else [])

    def delete(self, name):
        self.prints.pop(name, None); self.save()

def utter_audio(frames):
    """一句话的声音：去掉前后静音；太短就往前多带一点（短句“确认”也能认）。"""
    import numpy as np
    if not frames: return np.zeros(0, np.float32)
    a = np.concatenate(frames)
    voiced = [i for i, f in enumerate(frames) if float(np.sqrt(np.mean(f * f))) > 0.008]
    if voiced:
        n = len(frames[0]); s0, s1 = max(0, voiced[0] - 3) * n, min(len(frames), voiced[-1] + 4) * n
        seg = a[s0:s1]
        if len(seg) >= 16000 * 1.5: return seg[-16000 * 10:]
    return a[-int(16000 * 2.5):]

OWN_TITLES = ("语音助理 小安（voicemate）", "小安执行过的动作")

def _target_window():
    """老板正在看的窗口：前台窗口；前台是小安自己时，按 Z 序找下一个可见的普通窗口。"""
    import ctypes
    from ctypes import wintypes
    u, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    def title(h):
        n = u.GetWindowTextLengthW(h); b = ctypes.create_unicode_buffer(n + 1); u.GetWindowTextW(h, b, n + 1); return b.value
    def ok(h):
        if not u.IsWindowVisible(h) or u.IsIconic(h): return False
        t = title(h)
        if not t or t in OWN_TITLES or t in ("Program Manager",): return False
        cl = ctypes.c_int(0); dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cl), 4)
        if cl.value: return False
        r = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(r))
        return (r.right - r.left) > 300 and (r.bottom - r.top) > 200
    h = u.GetForegroundWindow()
    if not ok(h):
        h = u.GetTopWindow(None)
        while h and not ok(h): h = u.GetWindow(h, 2)
    if not h: return None, "", None
    r = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(r))
    return h, title(h), (r.left, r.top, r.right, r.bottom)

def _printwindow(h, w, hgt):
    """PrintWindow 直接取窗口内容（被小安窗口挡住也能取到）。失败返回 None。"""
    import ctypes
    from PIL import Image
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    hdc = u.GetWindowDC(h); mdc = g.CreateCompatibleDC(hdc); bmp = g.CreateCompatibleBitmap(hdc, w, hgt)
    g.SelectObject(mdc, bmp)
    try:
        if not u.PrintWindow(h, mdc, 2): return None
        class BIH(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                        ("x", ctypes.c_int32), ("y", ctypes.c_int32), ("c", ctypes.c_uint32), ("i", ctypes.c_uint32)]
        bi = BIH(ctypes.sizeof(BIH), w, -hgt, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * hgt * 4)
        g.GetDIBits(mdc, bmp, 0, hgt, buf, ctypes.byref(bi), 0)
        im = Image.frombuffer("RGBX", (w, hgt), buf, "raw", "BGRX", 0, 1).convert("RGB")
        return None if im.getextrema()[0][1] < 8 else im       # 全黑 = 这个程序不支持 PrintWindow
    finally:
        g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(h, hdc)

def grab_screen(maxside=1600):
    """截老板正在看的窗口，返回 (jpg_base64, 标题, 尺寸说明)。不落盘。"""
    import base64, io
    from PIL import ImageGrab
    h, t, rc = _target_window()
    im = None
    if h:
        w, hgt = rc[2] - rc[0], rc[3] - rc[1]
        try: im = _printwindow(h, w, hgt)
        except Exception as e: logf("printwindow", repr(e))
        if im is None: im = ImageGrab.grab(bbox=rc, all_screens=True)
    else:
        im = ImageGrab.grab(all_screens=True); t = "整个屏幕"
    size = "%dx%d" % im.size
    if max(im.size) > maxside:
        k = maxside / max(im.size); im = im.resize((int(im.size[0] * k), int(im.size[1] * k)))
    b = io.BytesIO(); im.save(b, "JPEG", quality=78)
    return base64.b64encode(b.getvalue()).decode(), t, size

SENS_RE = re.compile(r"([?&#;](?:[^=&#;\s]*?(?:sid|token|code|ticket|session|auth|key|sig|signature|passw|pwd|access|refresh|credential|state)[^=&#;\s]*)=)[^&#;\s]*", re.I)
BROWSERS = ("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "360se.exe", "qqbrowser.exe", "sogouexplorer.exe")
UIA_PS = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$e = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]%d)
$c = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Edit)
foreach ($x in $e.FindAll([Windows.Automation.TreeScope]::Descendants, $c)) {
  $n = $x.Current.Name
  if ($n -match '地址|Address|搜索栏|URL|网址') { try { $x.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value; break } catch {} }
}
"""

def browser_url():
    """老板正在看的浏览器窗口的网址（UI 自动化读地址栏，只读）。返回 (url, 标题, 错误)。"""
    import ctypes, subprocess
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    h, title, _ = _target_window()
    if not h: return "", "", "没找到窗口"
    pid = ctypes.c_ulong(); u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    hp = k.OpenProcess(0x1000, False, pid.value); buf = ctypes.create_unicode_buffer(512); n = ctypes.c_ulong(512)
    k.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)); k.CloseHandle(hp)
    exe = os.path.basename(buf.value).lower()
    if exe not in BROWSERS: return "", title, "前台窗口不是浏览器（%s：%s）" % (exe, title[:30])
    r = subprocess.run(["powershell", "-NoProfile", "-Command", UIA_PS % h], capture_output=True, text=True,
                       timeout=15, creationflags=0x08000000, encoding="utf-8", errors="replace")
    url = (r.stdout or "").strip().splitlines()
    return (url[0].strip() if url else ""), title, ("" if url else "地址栏没读到")

def norm(t):
    return re.sub(r"[\s，。！？、,.!?：:；;“”\"'…~—-]", "", t)

CONNECTING = "正在连大脑，几秒就好（这时说的话连上后马上回答）…"

class Core:
    """不带界面的核心：识别 → 大脑 → 合成 → 播放，打断。界面和测试都用它。"""
    def __init__(self, ui, mute=False):
        self.ui = ui                       # ui(kind, payload)
        self.key = read_cred("callcue-dashscope")
        if not self.key: ui("status", "凭据管理器里没有 callcue-dashscope，用不了")
        self.player = Player(mute)
        self.cue_id, self.drop, self.tts, self.reply = None, set(), None, ""
        self.spoken, self.speak_end = "", 0.0
        self.t_user_end, self.t_first_audio = None, None
        self.link = BrainLink(self.on_brain, lambda s: ui("status", s))
        self.backlog = []
        def on_conn():
            self.link.send({"t": "start", "mode": "assistant", "background": "client=" + ("dry" if DRY or mute else "main")})
            self.ui("ready", None)     # 同一条连接按顺序处理：start 之后的话大脑会排在预热后面，不用再干等
            for t in self.backlog: self.link.send({"t": "text", "who": "me", "text": t})
            self.backlog = []
        self.link.after_connect = lambda: threading.Thread(target=on_conn, daemon=True).start()
        self.asr = AliyunASR(self.key, self.on_partial, self.on_final, lambda s: ui("status", s))
        self.spk = Speakers()
        self.ubuf, self.enrolling, self.enroll_buf = [], False, []
        self.show = ""

    # ----- 听 -----
    def feed(self, frame):
        if self.enrolling:
            self.enroll_buf.append(frame); return
        self.ubuf.append(frame)
        if len(self.ubuf) > 16000 * 15 // max(1, len(frame)): del self.ubuf[:len(self.ubuf) // 3]
        self.asr.feed(frame)

    def is_echo(self, text):
        """外放时麦克风会收到助理自己的声音：识别出的字大多在刚念的回复里，就当回声。"""
        if not (self.player.playing or time.time() - self.speak_end < 1.2): return False
        t, ref = norm(text), norm(self.spoken)
        if len(t) < 2 or not ref: return len(t) < 2
        return sum(c in ref for c in t) / len(t) >= 0.6

    def interrupt(self, why="", heard=""):
        logf("voicemate interrupt", why, "听到:", heard[:30], "cue", self.cue_id)
        if self.cue_id is not None: self.drop.add(self.cue_id)
        self.player.stop()
        if self.tts: self.tts.cancel(); self.tts = None
        self.ui("interrupt", why)

    def on_partial(self, text):
        if not text or self.is_echo(text): return
        if self.player.playing or self.tts: self.interrupt("你一开口我就停", text)
        self.ui("partial", text)

    def on_final(self, text):
        text = text.strip()
        if not text or self.is_echo(text): return
        if self.player.playing or self.tts: self.interrupt("", text)
        self.t_user_end, self.t_first_audio = time.time(), None
        frames, self.ubuf = self.ubuf, []
        try: spk = self.spk.identify(utter_audio(frames))
        except Exception as e: logf("声纹识别失败", repr(e)); spk = {"level": "stranger", "name": "没认出", "score": None}
        self.ui("me", (text, spk))
        if not self.link.send({"t": "text", "who": "me", "text": text, "spk": spk}):
            self.backlog.append(text); self.ui("status", "还在连大脑，这句话连上后马上回答"); return
        self._preopen()

    def send_typed(self, text):
        """窗口里打字：等同老板本人。"""
        text = text.strip()
        if not text: return
        if self.player.playing or self.tts: self.interrupt("", "")
        self.t_user_end, self.t_first_audio = time.time(), None
        spk = {"level": "typed", "name": OWNER}
        self.ui("me", (text, spk))
        if not self.link.send({"t": "text", "who": "me", "text": text, "spk": spk}):
            self.ui("status", "大脑还没连上，这句没发出去"); return
        self._preopen()

    def _preopen(self):
        """大脑想回复的同时先把合成连接建好（省掉约 0.2–0.3 秒握手）。"""
        box = {"g": None}
        def mk():
            try:
                self.pre = (TTSStream(self.key, lambda pcm: box["g"] is not None and self.player.put(box["g"], pcm), self._first_audio), box)
            except Exception as e:
                self.pre = None; logf("tts preopen", repr(e))
        self.pre = None
        threading.Thread(target=mk, daemon=True).start()

    # ----- 说 -----
    def on_brain(self, m):
        t = m.get("t")
        if t in ("cue_start", "cue_end"): logf("voicemate", t, m.get("id"), "dropped" if m.get("id") in self.drop else "")
        if t == "cue_start":
            self.cue_id, self.reply, self.show = m["id"], "", ""
            self.player.stop(); gen = self.player.gen
            for _ in range(40):                       # 预建的连接最多再等 0.4 秒
                if getattr(self, "pre", None) is not None: break
                time.sleep(0.01)
            pre, self.pre = getattr(self, "pre", None), None
            if pre and not pre[0].dead and time.time() - pre[0].born < 8:
                self.tts = pre[0]; pre[1]["g"] = gen
            else:
                try:
                    self.tts = TTSStream(self.key, lambda pcm, g=gen: self.player.put(g, pcm), self._first_audio)
                except Exception as e:
                    self.tts = None; self.ui("status", "合成连不上：%s" % e)
        elif t == "cue_delta" and m["id"] not in self.drop:
            self.reply += m["d"]; self.spoken = self.reply
            self.show += m.get("show", m["d"])
            if self.tts and m["d"]: self.tts.feed(m["d"])
            self.ui("reply", self.show)
        elif t == "cue_end" and m["id"] not in self.drop:
            if self.tts: self.tts.finish(); self.tts = None
            self.speak_end = time.time() + 2
            self.ui("reply_done", self.show)
        elif t in ("confirm", "card_done"): self.ui(t, m)
        elif t == "detail": self.ui("detail", (m.get("title", "详细"), m.get("text", "")))
        elif t == "screen_req": threading.Thread(target=self._shot, daemon=True).start()
        elif t == "browser_req": threading.Thread(target=self._browser, daemon=True).start()
        elif t == "actlog": self.ui("actlog", m.get("items") or [])
        elif t == "status": self.ui("status", m["msg"])
        elif t == "err": self.ui("status", "出错：" + m["msg"])

    def _shot(self):
        t0 = time.time()
        try:
            jpg, title, size = grab_screen()
            self.link.send({"t": "screen", "jpg": jpg, "title": title, "size": size})
            logf("voicemate 截图", title[:40], size, "%dKB" % (len(jpg) * 3 // 4 // 1024), "%.2fs" % (time.time() - t0))
            self.ui("status", "看了一眼：" + title[:30])
        except Exception as e:
            logf("voicemate 截图失败", repr(e)); self.link.send({"t": "screen", "err": repr(e)[:100]})

    def _browser(self):
        try:
            url, title, err = browser_url()
        except Exception as e:
            url, title, err = "", "", repr(e)[:100]
        logf("voicemate 浏览器网址", re.sub(r"[?#].*$", "", url)[:80], title[:30], err)
        self.link.send({"t": "browser", "url": url, "title": title, "err": err})

    def act(self, aid, ok):
        self.link.send({"t": "act", "id": aid, "ok": ok})

    def _first_audio(self):
        if self.t_user_end and self.t_first_audio is None:
            self.t_first_audio = time.time()
            lat = self.t_first_audio - self.t_user_end
            logf("voicemate latency 识别出句→开口 %.2fs" % lat)
            self.ui("latency", lat)

    def close(self):
        self.asr.stop.set(); self.link.close()
        if self.tts: self.tts.cancel()

# ---------------- 窗口 ----------------
class App:
    def __init__(self):
        import tkinter as tk
        self.tk, self.ev = tk, queue.Queue()
        r = self.root = tk.Tk()
        if DRY: r.withdraw()
        r.title("语音助理 小安（voicemate）"); r.attributes("-topmost", True)
        s = r.winfo_fpixels("1i") / 96.0
        r.geometry("%dx%d+60+60" % (int(580 * s), int(720 * s))); r.configure(bg="#f7f9fc")
        self.listening = True
        self.save = tk.BooleanVar(value=True)
        bar = tk.Frame(r, bg="#f7f9fc"); bar.pack(fill="x", padx=8, pady=6)
        self.btn = tk.Button(bar, text="⏸ 暂停聆听", command=self.toggle, width=10); self.btn.pack(side="left")
        tk.Button(bar, text="■ 别说了", command=lambda: self.core.interrupt("已停"), width=8).pack(side="left", padx=4)
        tk.Checkbutton(bar, text="保存文字记录", variable=self.save, bg="#f7f9fc").pack(side="left", padx=6)
        tk.Button(bar, text="动作记录", command=self.show_log, width=8).pack(side="right")
        tk.Button(bar, text="登记声纹", command=self.enroll_dialog, width=8).pack(side="right", padx=4)
        self.actlog, self.card_id = [], None
        self.big = tk.Label(r, text=CONNECTING, font=("Microsoft YaHei", 15, "bold"),
                            fg="#1a2b4c", bg="#eaf1fb", justify="left", anchor="nw", wraplength=int(520 * s), padx=10, pady=8)
        self.big.pack(fill="x", padx=8)
        self.vp_warn = tk.Label(r, text="⚠ 尚未登记老板声纹，认不出的人按老板处理（点右上「登记声纹」登记老板本人）", fg="#c62828", bg="#fde7e7",
                                font=("Microsoft YaHei", 10, "bold"), anchor="w", padx=8)
        self.card = tk.Frame(r, bg="#fff4d6", highlightthickness=2, highlightbackground="#e0a800")
        self.card_head = tk.Label(self.card, font=("Microsoft YaHei", 11, "bold"), bg="#fff4d6", fg="#7a4b00", anchor="w", justify="left", wraplength=int(520 * s))
        self.card_head.pack(fill="x", padx=8, pady=(6, 2))
        self.card_body = tk.Text(self.card, font=("Microsoft YaHei", 10), height=5, wrap="word", relief="flat", bg="#fffaf0")
        self.card_body.pack(fill="x", padx=8)
        cb = tk.Frame(self.card, bg="#fff4d6"); cb.pack(fill="x", padx=8, pady=6)
        self.card_ok = tk.Button(cb, text="✔ 确认执行", width=12, bg="#2e7d32", fg="white", command=lambda: self.card_click(True))
        self.card_ok.pack(side="left")
        tk.Button(cb, text="✖ 取消", width=8, command=lambda: self.card_click(False)).pack(side="left", padx=6)
        self.card_hint = tk.Label(cb, bg="#fff4d6", fg="#7a4b00", font=("Microsoft YaHei", 9), anchor="w"); self.card_hint.pack(side="left", padx=4)
        self.card_after = self.big
        self.txt = tk.Text(r, font=("Microsoft YaHei", 11), wrap="word", relief="flat"); self.txt.pack(fill="both", expand=True, padx=8, pady=6)
        self.txt.tag_config("me", foreground="#555"); self.txt.tag_config("other", foreground="#b26a00"); self.txt.tag_config("detail", foreground="#1a2b4c", background="#f2f6ec", lmargin1=12, lmargin2=12); self.txt.tag_config("bot", foreground="#1f4e9c"); self.txt.tag_config("partial", foreground="#aab")
        foot = tk.Frame(r, bg="#f7f9fc"); foot.pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        tk.Label(foot, text="建议戴耳机（外放时也能用，但偶尔会把自己的声音当成你在说话）。默认不录音。", fg="#888", bg="#f7f9fc",
                 font=("Microsoft YaHei", 9)).pack(anchor="w")
        inp = tk.Frame(r, bg="#f7f9fc"); inp.pack(side="bottom", fill="x", padx=8, pady=(0, 4))
        tk.Label(inp, text="打字给小安（回车发送，Shift+回车换行；文件拖进窗口自动填路径）：", fg="#555", bg="#f7f9fc",
                 font=("Microsoft YaHei", 9)).pack(anchor="w")
        row = tk.Frame(inp, bg="#f7f9fc"); row.pack(fill="x")
        self.entry = tk.Text(row, height=3, font=("Microsoft YaHei", 10), wrap="word", relief="solid", bd=1)
        self.entry.pack(side="left", fill="x", expand=True)
        tk.Button(row, text="发送", width=6, command=self.send_text).pack(side="left", padx=(4, 0), fill="y")
        self.entry.bind("<Return>", lambda e: (self.send_text(), "break")[1])
        self.entry.bind("<Shift-Return>", lambda e: None)
        try:
            import windnd
            windnd.hook_dropfiles(r, func=self.on_drop, force_unicode=True)
        except Exception as e:
            logf("拖放不可用", repr(e))
        self.status = tk.Label(foot, text="", fg="#555", bg="#f7f9fc", font=("Microsoft YaHei", 9), anchor="w"); self.status.pack(fill="x")
        self.lat = ""
        self.core = Core(lambda k, p: self.ev.put((k, p)), mute=DRY)
        self.stop_cap = threading.Event()
        def sink(frame, info):
            if info is not None: self.ev.put(("status", "麦克风：" + info)); return
            if self.listening: self.core.feed(frame)
        if not DRY: threading.Thread(target=capture, args=("me", sink, self.stop_cap), daemon=True).start()
        r.protocol("WM_DELETE_WINDOW", self.quit)
        r.after(500, self.vp_check)
        r.after(40, self.poll)

    def toggle(self):
        self.listening = not self.listening
        self.btn.config(text="⏸ 暂停聆听" if self.listening else "▶ 继续聆听")
        self.status.config(text="在听" if self.listening else "已暂停聆听（麦克风不送识别）")

    @staticmethod
    def label(spk):
        spk = spk or {}
        lv, sc = spk.get("level"), spk.get("score")
        if lv == "typed": return "老板（打字）"
        if lv in (None, "unenrolled"): return "我"
        nm = {"boss": OWNER, "maybe": OWNER + "?", "known": spk.get("name", "")}.get(lv, spk.get("name") or "陌生人")
        return nm + (" %.2f" % sc if isinstance(sc, (int, float)) else "")

    def line(self, who, text, spk=None):
        if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
        head = (self.label(spk) if who == "me" else "小安") + "："
        tag = "bot" if who != "me" else ("me" if (spk or {}).get("level") in (None, "unenrolled", "boss", "typed") else "other")
        text = SENS_RE.sub(r"\1***", text)        # 网址里的登录凭证参数不显示、不存
        self.txt.insert("end", head + text + "\n", tag); self.txt.see("end")
        if self.save.get():
            os.makedirs(REC_DIR, exist_ok=True)
            with open(os.path.join(REC_DIR, time.strftime("%Y%m%d") + ".txt"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + head + text + "\n")

    def vp_check(self):
        """老板的声纹登记好以前，一直挂着红色提示。"""
        if OWNER in self.core.spk.prints: self.vp_warn.pack_forget()
        elif not self.vp_warn.winfo_ismapped(): self.vp_warn.pack(fill="x", padx=8, pady=(4, 0), after=self.big)
        self.root.after(2000, self.vp_check)

    def send_text(self):
        t = self.entry.get("1.0", "end").strip()
        if t:
            self.entry.delete("1.0", "end"); self.core.send_typed(t)

    def on_drop(self, files):
        for f in files:
            self.entry.insert("insert", ('"%s"' % f if " " in f else f) + " ")
        self.entry.focus_set()

    def enroll_dialog(self):
        tk = self.tk
        w = tk.Toplevel(self.root); w.title("登记声纹"); w.attributes("-topmost", True); w.configure(bg="#f7f9fc")
        tk.Label(w, text="声纹属于个人生物信息：只在本人在场并同意时登记，只存在这台笔记本上，不上传。", fg="#c62828", bg="#f7f9fc",
                 font=("Microsoft YaHei", 9), wraplength=460, justify="left").pack(anchor="w", padx=10, pady=(8, 2))
        f1 = tk.Frame(w, bg="#f7f9fc"); f1.pack(fill="x", padx=10)
        tk.Label(f1, text="名字：", bg="#f7f9fc").pack(side="left")
        name = tk.Entry(f1, width=12); name.insert(0, OWNER); name.pack(side="left")
        tk.Label(f1, text="（老板本人就填“%s”）" % OWNER, fg="#888", bg="#f7f9fc").pack(side="left")
        agree = tk.BooleanVar(value=False)
        tk.Checkbutton(w, text="本人在场，同意登记自己的声纹", variable=agree, bg="#f7f9fc").pack(anchor="w", padx=10)
        tk.Label(w, text="点“开始录音”后，用平常说话的音量把下面几句念完（约 25 秒）：", bg="#f7f9fc").pack(anchor="w", padx=10, pady=(6, 0))
        tk.Label(w, text="\n".join(ENROLL_TEXT), font=("Microsoft YaHei", 12), bg="#eaf1fb", justify="left", padx=8, pady=6).pack(fill="x", padx=10)
        st = tk.Label(w, text="", bg="#f7f9fc", fg="#1f4e9c", font=("Microsoft YaHei", 10, "bold")); st.pack(anchor="w", padx=10, pady=4)
        def start():
            nm = name.get().strip()
            if not nm: st.config(text="先填名字"); return
            if not agree.get(): st.config(text="要本人在场并勾选同意才能登记"); return
            if self.core.spk.ex is None: st.config(text="声纹模型还没加载好，稍等几秒再点"); return
            self.core.interrupt("", ""); self.core.enroll_buf = []; self.core.enrolling = True; btn.config(state="disabled")
            t_end = time.time() + 25
            def tick():
                left = t_end - time.time()
                if left > 0:
                    st.config(text="录音中……还剩 %d 秒（念完可以提前点“完成”）" % left); w.after(300, tick)
                else: finish()
            def finish():
                if not self.core.enrolling: return
                self.core.enrolling = False
                import numpy as np
                frames = self.core.enroll_buf; self.core.enroll_buf = []
                try:
                    n, low = self.core.spk.enroll(nm, np.concatenate(frames) if frames else np.zeros(0, np.float32))
                    st.config(text="登记好了：%s 第 %d 份（%d 段，稳定度 %.2f）。可以换个状态再登记一份，识别时取最像的那份。" % (nm, len(Speakers.embs(self.core.spk.prints[nm])), n, low)); refresh()
                except Exception as e:
                    st.config(text="没登记成功：%s" % e)
                btn.config(state="normal")
            done_btn.config(command=finish, state="normal"); tick()
        bb = tk.Frame(w, bg="#f7f9fc"); bb.pack(fill="x", padx=10)
        btn = tk.Button(bb, text="开始录音", width=10, command=start); btn.pack(side="left")
        done_btn = tk.Button(bb, text="完成", width=8, state="disabled"); done_btn.pack(side="left", padx=6)
        tk.Label(w, text="已登记：", bg="#f7f9fc").pack(anchor="w", padx=10, pady=(10, 0))
        lb = tk.Listbox(w, height=4); lb.pack(fill="x", padx=10)
        def refresh():
            lb.delete(0, "end")
            for k, v in self.core.spk.prints.items(): lb.insert("end", "%s　共 %d 份（最近一次 %s）" % (k, len(Speakers.embs(v)), v.get("t", "")))
        def delete():
            sel = lb.curselection()
            if sel:
                k = list(self.core.spk.prints)[sel[0]]; self.core.spk.delete(k); refresh(); st.config(text="已删除 %s 的声纹" % k)
        tk.Button(w, text="删除选中的声纹", command=delete).pack(anchor="w", padx=10, pady=(4, 10))
        def on_close():
            self.core.enrolling = False; w.destroy()
        w.protocol("WM_DELETE_WINDOW", on_close)
        refresh()

    def poll(self):
        try:
            while True:
                k, p = self.ev.get_nowait()
                if k == "status": self.status.config(text=(p + ("　" + self.lat if self.lat else ""))[:100])
                elif k == "partial":
                    if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
                    self.txt.insert("end", "我：" + p + "\n", "partial"); self.txt.see("end")
                elif k == "me": self.line("me", *(p if isinstance(p, tuple) else (p, None)))
                elif k == "ready":
                    if self.big.cget("text") == CONNECTING: self.big.config(text="连上了，直接说话就行，比如“今天有什么要我拍板的？”")
                elif k == "reply": self.big.config(text=SENS_RE.sub(r"\1***", p))
                elif k == "reply_done": self.line("bot", p.strip())
                elif k == "interrupt" and p: self.big.config(text="（" + p + "）")
                elif k == "detail":
                    self.txt.insert("end", "——%s——\n%s\n——————\n" % p, "detail"); self.txt.see("end")
                elif k == "confirm": self.show_card(p)
                elif k == "card_done": self.card_done(p)
                elif k == "actlog": self.actlog = p; self.fill_log()
                elif k == "latency": self.lat = "上一句：你说完→我开口 %.1f 秒" % p; self.status.config(text=self.lat)
        except queue.Empty:
            pass
        self.root.after(40, self.poll)

    def show_card(self, m):
        self.card_id = m["id"]
        self.card_head.config(text="要执行：%s → %s%s" % (m["title"], m["target"], "　（插队）" if m.get("steer") else ""))
        self.card_body.config(state="normal"); self.card_body.delete("1.0", "end"); self.card_body.insert("1.0", m["text"]); self.card_body.config(state="disabled")
        if m.get("red"):
            self.card.config(highlightbackground="#c62828", bg="#fde7e7")
            self.card_hint.config(text="%s：点按钮确认；口头确认要声纹 ≥0.75" % (m.get("why") or "红线动作"), fg="#c62828")
        else:
            self.card.config(highlightbackground="#e0a800", bg="#fff4d6")
            self.card_hint.config(text="也可以说“确认 / 对 / 发吧”；说“算了”取消", fg="#7a4b00")
        self.card_ok.config(state="normal")
        self.card.pack(fill="x", padx=8, pady=(6, 0), after=self.big)
        try:
            if not DRY: self.root.deiconify(); self.root.lift()
        except Exception: pass

    def card_click(self, ok):
        if self.card_id:
            self.card_ok.config(state="disabled"); self.core.act(self.card_id, ok)

    def card_done(self, m):
        if m.get("id") != self.card_id: return
        self.card_head.config(text=self.card_head.cget("text") + "　—— " + (m.get("result") or ""))
        self.card_id = None; self.card_ok.config(state="disabled")
        self.root.after(2500, lambda: self.card_id is None and self.card.pack_forget())

    def show_log(self):
        tk = self.tk
        if getattr(self, "logwin", None) and self.logwin.winfo_exists():
            self.logwin.lift()
        else:
            self.logwin = w = tk.Toplevel(self.root); w.title("小安执行过的动作"); w.attributes("-topmost", True)
            self.logtxt = tk.Text(w, font=("Microsoft YaHei", 10), wrap="word", width=70, height=24); self.logtxt.pack(fill="both", expand=True)
        self.core.link.send({"t": "actlog"}); self.fill_log()

    def fill_log(self):
        if not (getattr(self, "logwin", None) and self.logwin.winfo_exists()): return
        t = self.logtxt; t.config(state="normal"); t.delete("1.0", "end")
        for i in reversed(self.actlog):
            t.insert("end", "%s　%s　%s → %s（%s确认）\n  听到：%s\n  内容：%s\n  结果：%s\n\n" % (
                i.get("bj", ""), "【%s】" % (i.get("why") or "红线") if i.get("red") else "", i.get("title", ""), i.get("target", ""), i.get("by", ""),
                i.get("heard", ""), i.get("text", "").replace("\n", " ")[:300], i.get("result", "")))
        if not self.actlog: t.insert("end", "还没有执行过动作。")
        t.config(state="disabled")

    def quit(self):
        try: self.stop_cap.set(); self.core.close()
        finally: self.root.destroy()

def filetest(path):
    import numpy as np, wave
    w = wave.open(path); a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    lats, lv, me_t = [], [0.0], [0.0]
    def ui(k, p):
        if k == "me": me_t[0] = lv[0]
        if k in ("me", "reply_done", "status"): print(k, p)
        if k == "latency":
            tot = time.time() - me_t[0]; lats.append(tot)
            print("   说完→开口 %.2fs（其中 识别出句→开口 %.2fs）" % (tot, p))
    core = Core(ui, mute=True)
    core.link.connected.wait(60); time.sleep(6)
    while not core.asr.ok: time.sleep(0.2)
    t0 = time.time(); speech_end = {}
    for i in range(0, len(a) - cc.FRAME, cc.FRAME):
        while time.time() < t0 + i / cc.SR: time.sleep(0.004)
        fr = a[i:i + cc.FRAME]; core.feed(fr)
        if float(np.sqrt(np.mean(fr * fr))) > 0.01: lv[0] = time.time()
    for _ in range(400): core.feed(np.zeros(cc.FRAME, np.float32)); time.sleep(0.03)
    if lats: print("说完→开口 平均 %.2fs（%d 句）" % (sum(lats) / len(lats), len(lats)))
    core.close()

if __name__ == "__main__":
    import numpy, soundcard        # noqa: 主线程先 import（COM）
    import warnings; warnings.filterwarnings("ignore")
    if "--spktest" in sys.argv:       # 自测：用 spktest 里的合成音色登记 + 识别（声纹存临时文件，不碰正式的）
        import glob, wave, numpy as np, tempfile
        os.environ["VOICEMATE_VP"] = VP_FILE = os.path.join(tempfile.gettempdir(), "vm_vp_test.json")
        globals()["VP_FILE"] = VP_FILE
        d = sys.argv[sys.argv.index("--spktest") + 1]
        rd = lambda f: np.frombuffer(wave.open(f).readframes(10 ** 8), np.int16).astype(np.float32) / 32768
        voices = sorted({os.path.basename(f).rsplit("_", 1)[0] for f in glob.glob(os.path.join(d, "*.wav"))})
        sp = Speakers(); sp.prints = {}
        while sp.ex is None: time.sleep(0.1)
        enrolled = voices[:6]                       # 6 个登记，其余 8 个当陌生人
        for i, v in enumerate(enrolled):
            name = OWNER if i == 0 else v
            n, low = sp.enroll(name, np.concatenate([rd(os.path.join(d, "%s_%d.wav" % (v, k))) for k in range(6)]))
        ok = bad = mid = 0; ts = []; rows = []
        for v in voices:
            for k in (6, 7):
                t0 = time.time(); r = sp.identify(utter_audio([rd(os.path.join(d, "%s_%d.wav" % (v, k)))])); ts.append(time.time() - t0)
                want = (OWNER if v == enrolled[0] else v) if v in enrolled else "陌生人"
                got = r["name"] if r["level"] in ("boss", "known", "stranger") else "认不准"
                ok += got == want; mid += got == "认不准"; bad += got not in (want, "认不准")
                rows.append("%s→%s %s" % (v, got, r.get("score")))
        print("\n".join(rows))
        print("共 %d 句：判对 %d，认不准 %d，认错 %d；每句耗时 平均 %.0f ms" % (len(rows), ok, mid, bad, 1000 * sum(ts) / len(ts)))
        os.remove(VP_FILE)
    elif "--url" in sys.argv:         # 自测：读前台浏览器网址（只读）
        try: import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception: pass
        t0 = time.time(); print(browser_url(), "%.1fs" % (time.time() - t0))
    elif "--shot" in sys.argv:          # 自测：截一张存到 %TEMP%\vm_shot.jpg
        import base64
        try: import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception: pass
        t0 = time.time(); jpg, title, size = grab_screen()
        open(os.path.join(os.environ["TEMP"], "vm_shot.jpg"), "wb").write(base64.b64decode(jpg))
        print(title, size, "%dKB" % (len(jpg) * 3 // 4 // 1024), "%.2fs" % (time.time() - t0))
    elif "--file" in sys.argv:
        filetest(sys.argv[sys.argv.index("--file") + 1])
    else:
        try:
            import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        app = App()
        if DRY:
            def done():
                app.show_card({"id": "x", "title": "发消息", "target": "测试", "text": "（老板语音指示）测试", "red": True})
                app.card_done({"id": "x", "result": "已执行"})
                logf("voicemate dry", "OK 界面已建好，大脑" + ("在线" if app.core.link.connected.is_set() else "未连上"), "状态:", app.status.cget("text")[:60])
                app.quit()
            def typed():
                app.entry.insert("1.0", "测试：用一句话说你是谁，再把路径 D:\\测试\\a b.pdf 原样写在屏幕上")
                app.send_text()
            app.root.after(9000, typed)
            orig = app.line
            def line(who, text, spk=None):
                logf("voicemate dry 对话", app.label(spk) if who == "me" else "小安", text.replace("\n", "⏎")[:120]); orig(who, text, spk)
            app.line = line
            app.root.after(20000, done)
        app.root.mainloop()
