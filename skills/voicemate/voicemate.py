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
IV_MODEL = "claude-sonnet-5-5"            # 面试模式出回答用的模型（先求快）
TTS_SR = 24000
TTS_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CONF["silence"] = 0.5                     # 停顿 0.5 秒算说完一句
DRY = "--dry" in sys.argv                # 体检：窗口隐藏、不开麦克风，20 秒后退出
if DRY and os.environ.get("VM_TEST_BRAIN_FAIL"):     # 体检演练“大脑起不来”：不碰正式大脑
    CONF.update(remote_sock="/Users/<you>/.callcue/nonexistent.sock", local_port=47393, remote_cmd="echo callcue brain FAILED; exit 1")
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
    """把 PCM 块放进环形缓冲，后台线程写给默认扬声器。
    12-29 改（老板反馈卡顿有杂音）：原来声卡缓冲只有 50ms，识别/声纹/界面线程一卡就断流出咔哒声，打断时也是硬切。
    现在：声卡缓冲 150ms 且一直写满；每段先攒 200ms（最多等 300ms）再开播；数据没跟上时把剩下的淡出、续上时淡入；
    stop() 时把紧接着的 20ms 淡出写完再静音，不留咔哒声。每段结束记一行日志（等数据次数、声卡断流次数）。"""
    SLICE = TTS_SR // 50                 # 20ms
    DEV_BUF = int(TTS_SR * 0.15)         # 声卡缓冲 150ms
    PRE, PRE_WAIT, IDLE = 0.20, 0.30, 1.5
    FADE = TTS_SR // 200                 # 5ms

    def __init__(self, mute=False):
        self.mute, self.gen, self.last_audio = mute, 0, 0.0
        self.buf, self.nbuf, self.lock = [], 0, threading.Lock()
        self.fade_out_req = False
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def playing(self):
        return self.nbuf > 0 or time.time() - self.last_audio < 0.4

    def put(self, gen, pcm):
        if gen != self.gen or not pcm: return
        if len(pcm) % 2: pcm = pcm[:-1]
        import numpy as np
        a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        with self.lock:
            if gen != self.gen: return
            if not self.buf: self.t_first = time.time()
            self.buf.append(a); self.nbuf += len(a)

    def stop(self):
        with self.lock:
            self.gen += 1; self.fade_out_req = True

    def _take(self, n):
        """从缓冲取最多 n 个样本（持锁调用）。"""
        import numpy as np
        out, got = [], 0
        while self.buf and got < n:
            a = self.buf[0]; k = min(n - got, len(a))
            out.append(a[:k]); got += k
            if k == len(a): self.buf.pop(0)
            else: self.buf[0] = a[k:]
        self.nbuf -= got
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _run(self):
        import numpy as np, ctypes
        if self.mute:
            while True:
                time.sleep(0.02)
                with self.lock:
                    if self.nbuf: self._take(self.nbuf); self.last_audio = time.time()
                    self.fade_out_req = False
        import soundcard as sc
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        try: ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 2)   # THREAD_PRIORITY_HIGHEST
        except Exception: pass
        ramp_in = np.linspace(0, 1, self.FADE, dtype=np.float32)
        zeros = np.zeros(self.SLICE, np.float32)
        while True:
            try:
                spk = sc.default_speaker(); logf("voicemate 播放设备", spk.name)
                with spk.player(samplerate=TTS_SR, channels=1, blocksize=self.DEV_BUF) as p:
                    state, silent_since, need_in, fresh = "idle", 0.0, True, False
                    seg_t, seg_starve, seg_under = 0.0, 0, 0
                    while True:
                        with self.lock:
                            stop_now = self.fade_out_req; self.fade_out_req = False
                            if stop_now:
                                tail = self._take(self.SLICE) if state == "play" else None
                                self.buf, self.nbuf = [], 0
                            n = self.nbuf
                        if stop_now:
                            if tail is not None and len(tail):
                                p.play(tail * np.linspace(1, 0, len(tail), dtype=np.float32))
                            if state != "idle":
                                logf("voicemate 播放 本段 %.1fs 被打断 等数据 %d 次 声卡断流 %d 次" % (seg_t, seg_starve, seg_under))
                            state, need_in, silent_since = ("gap", True, time.time()) if state != "idle" else ("idle", True, 0.0)
                            fresh = True                      # 打断后的下一句算新的一段
                            continue
                        if state in ("idle", "gap"):
                            if n == 0:
                                if state == "gap":
                                    if time.time() - silent_since > self.IDLE:
                                        if not fresh: logf("voicemate 播放 本段 %.1fs 等数据 %d 次 声卡断流 %d 次" % (seg_t, seg_starve, seg_under))
                                        state = "idle"
                                    else:
                                        p.play(zeros)            # 段内停顿：写静音保持声卡不断流
                                        continue
                                time.sleep(0.01); continue
                            pre = self.PRE if state == "idle" else self.PRE / 2
                            if n < pre * TTS_SR and time.time() - getattr(self, "t_first", 0) < self.PRE_WAIT:
                                if state == "gap": p.play(zeros)
                                else: time.sleep(0.01)
                                continue
                            if state == "idle" or fresh: seg_t, seg_starve, seg_under = 0.0, 0, 0
                            else: seg_starve += 1          # 段内停了又续上：算一次“等数据”
                            fresh = False
                            state, need_in = "play", True
                        # play
                        with self.lock:
                            a = self._take(self.SLICE) if self.nbuf >= self.SLICE else None
                            if a is None:                     # 数据没跟上：剩下的淡出，转入段内停顿
                                a = self._take(self.nbuf); starve = True
                            else: starve = False
                        if len(a):
                            first_slice = need_in
                            if need_in and len(a) >= self.FADE: a = a.copy(); a[:self.FADE] *= ramp_in
                            need_in = False
                            if starve and len(a) >= self.FADE: a = a.copy(); a[-self.FADE:] *= ramp_in[::-1]
                            try:
                                if not first_slice and p._render_available_frames() >= self.DEV_BUF - self.SLICE // 2: seg_under += 1
                            except Exception: pass
                            p.play(a); self.last_audio = time.time(); seg_t += len(a) / TTS_SR
                        if starve:
                            state, need_in, silent_since = "gap", True, time.time()
                            with self.lock: self.t_first = time.time()
            except Exception as e:
                logf("player", repr(e)); time.sleep(1)

# ---------------- 声纹（全部在笔记本本地：模型、计算、登记的声纹都不出这台电脑） ----------------
VP_FILE = os.environ.get("VOICEMATE_VP") or os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "callcue", "voiceprints.json")
SPK_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "campplus_zh.onnx")
OWNER, HI, LO = CONF.get("owner_name") or "老板", 0.60, 0.55        # ≥0.60 认定是此人（老板 12-23 指示，原 0.70）；0.55–0.60 认不准（只对老板）；以下当陌生人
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
        scores = {n: max(float(v @ np.array(e)) for e in self.embs(p)) for n, p in self.prints.items()}
        best, sc = max(scores.items(), key=lambda x: x[1])
        self.last_v, self.last_owner = v, scores.get(OWNER)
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

OWN_TITLES = ("语音助理 小安（voicemate）", "小安执行过的动作", "面试提词（小安不出声）", "面试模式：开始前填一下")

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
        self.mute_flag = mute
        self.iv, self.lb, self.t_q_end = None, None, None     # 面试模式：设置、线上面试的电脑声音识别、面试官说完的时刻
        self.cur_call = None
        def on_conn():
            self.send_start()
            self.ui("ready", None)     # 同一条连接按顺序处理：start 之后的话大脑会排在预热后面，不用再干等
            for t in self.backlog: self.link.send({"t": "text", "who": "me", "text": t})
            self.backlog = []
        self.link.after_connect = lambda: threading.Thread(target=on_conn, daemon=True).start()
        self.asr = AliyunASR(self.key, self.on_partial, self.on_final, lambda s: ui("status", s))
        self.spk = Speakers()
        self.ubuf, self.enrolling, self.enroll_buf = [], False, []
        self.show = ""

    def send_start(self):
        """开场（换模式）：之前那通的回答编号作废，等大脑回 started 再收新回答（编号每通从头数，不能混用）。"""
        self.cur_call, self.drop = "pending", set()
        return self.link.send(self._start_msg())

    def _start_msg(self):
        if self.iv:
            return {"t": "start", "mode": "vinterview", "background": json.dumps(self.iv["opts"], ensure_ascii=False), "model": IV_MODEL}
        return {"t": "start", "mode": "assistant", "background": "client=" + ("dry" if DRY or self.mute_flag else "main")}

    # ----- 面试模式：小安不出声，只在屏幕上出回答 -----
    def start_interview(self, opts, online, capture_lb=True):
        self.interrupt("")
        self.iv = {"opts": opts, "online": online}
        logf("voicemate 面试模式 开", "线上" if online else "线下", opts.get("jd", ""), opts.get("resume", ""))
        self.iv_buf, self.iv_partial, self.iv_forced, self.iv_others = [], "", "", []
        self.send_start()
        if online and not self.lb:
            stop = threading.Event()
            asr2 = AliyunASR(self.key, self._iv_partial, self._iv_question,
                             lambda st: self.ui("status", "电脑声音识别：" + st))
            def sink(frame, info):
                if info is not None: self.ui("status", "听电脑播放的声音：" + info); return
                if self.listen_ok(): asr2.feed(frame)
            if capture_lb: threading.Thread(target=capture, args=("other", sink, stop), daemon=True).start()
            self.lb = (stop, asr2)

    def stop_interview(self):
        logf("voicemate 面试模式 关")
        self.iv = None
        if self.lb: self.lb[0].set(); self.lb[1].stop.set(); self.lb = None
        self._iv_cancel()
        self.send_start()

    listen_ok = staticmethod(lambda: True)       # 界面把“暂停聆听”接进来

    IV_HOLD = 0.45            # 面试官一句说完后再等这么久：他接着说（中间换气被切成两句）就合成一题，免得对半句话出回答

    QEND = re.compile(r"(？|\?|吗|呢|吧|么|嘛|怎么样|怎么做|为什么|为啥|说说|讲讲|聊聊|谈谈|介绍一下|解释一下|举个例子|是什么|是啥|什么|哪些|哪个|如何|多少|几个|对吧|是不是|有没有|能不能|可不可以)[。.!！~～]*$")

    QANY = re.compile(r"为什么|为啥|怎么|如何|什么|哪些|哪个|多少|吗|呢|？|\?|说说|讲讲|介绍一下|解释一下")

    def _iv_partial(self, text):
        if not text: return
        self.iv_partial = text
        if getattr(self, "iv_buf", None): logf("voicemate 面试 partial 推迟发题", text[:20])
        self._iv_cancel(2.5); self.ui("partial", ("面试官", text))

    def force(self):
        """老板按「出答案」/F8：把攒着的、正在说的，当场当成问题发出去。"""
        if not self.iv: return
        self._iv_cancel()
        if not getattr(self, "iv_buf", None) and self.iv_partial:
            t = self.iv_partial; self.iv_forced = norm(t)
            logf("voicemate 面试 手动出答案（用还没说完的话）", t[:30])
            self.ui("iv_q", (t + "（按了出答案）", None)); self.ui("card_q", t); self.iv_buf = [t]
        if getattr(self, "iv_buf", None):
            self.t_q_end = time.time(); return self._iv_flush(force=True)
        logf("voicemate 面试 手动出答案（没有新话）")
        self.t_q_end = time.time(); self.ui("card_q", "（按了出答案）"); self.ui("card_sent", None)
        self.link.send({"t": "text", "who": "other", "text": "（%s按了“出答案”：请就面试官刚才最后说的内容给出回答）" % OWNER})

    def _iv_cancel(self, later=None):
        t = getattr(self, "iv_timer", None)
        if t: t.cancel(); self.iv_timer = None
        if later and getattr(self, "iv_buf", None):     # 有人又开口了，先不发；万一只是杂音没出句，过一会儿照发
            self.iv_timer = threading.Timer(later, self._iv_flush); self.iv_timer.daemon = True; self.iv_timer.start()

    def _iv_question(self, text, spk=None, now=False):
        text = (text or "").strip()
        if not text or not self.iv: return
        self.iv_partial = ""
        f, self.iv_forced = getattr(self, "iv_forced", ""), ""
        if f:                                         # 按出答案时已经用半句发过了：同一句的完整版不再重复发
            t = norm(text)
            if t and (t.startswith(f) or f in t) and len(t) - len(f) < 6:
                logf("voicemate 面试 已手动发过，跳过", text[:30]); return
        self.ui("iv_q", (text, spk)); self.ui("card_q", text)
        self.iv_buf = getattr(self, "iv_buf", []) + [text]
        self.t_q_end = time.time()
        self._iv_cancel()
        if now or self.QEND.search(text): return self._iv_flush()      # 问句结尾：立刻出答案
        hold = 1.5 if self.HALF.search(text) else self.IV_HOLD           # “那你说一下，”“还有，”这种明显没说完的多等一会儿
        self.iv_timer = threading.Timer(hold, self._iv_flush); self.iv_timer.daemon = True; self.iv_timer.start()

    ACK = re.compile(r"^(好的?|好吧|嗯+|嗯哼|对+|是的?|行|明白了?|了解了?|ok|okay|哦+|噢+|没问题|可以|收到|h?m+|uh+|um+|en+|yeah|yes|right|sure)+$", re.I)
    HALF = re.compile(r"(一下|的话|就是|然后|比如|那个|这个|关于|还有|另外|而且|以及|首先|其次|和|跟|与|说|讲|问|想|看|那|嗯)[，,、…]*[。.]?$")

    def _iv_flush(self, force=False):
        self.iv_timer = None
        buf, self.iv_buf = getattr(self, "iv_buf", []), []
        q = "".join(buf).strip()
        if not q or not self.iv: return
        logf("voicemate 面试 发题 距出句 %.2fs" % (time.time() - (self.t_q_end or time.time())), q[:30])
        if self.ACK.match(norm(q)) and not force:   # 面试官只是附和（好的/嗯/对/OK/明白）：不出回答，等他下一句
            self.t_q_end = None; self.ui("card_drop", None); return
        self.ui("card_sent", None); self.t_q_open = self.t_q_end
        if not self.link.send({"t": "text", "who": "other", "text": q}):
            self.ui("status", "大脑还没连上，这句没送出去")
            self.ui("card_fail", None)

    def _iv_mic(self, text):
        """面试模式下麦克风的一句话：认出是老板 → 他在作答（记进上下文）；不是老板 → 面试官在问（线上面试时面试官走电脑声音，麦克风里别人的声音不重复算）。"""
        frames, self.ubuf = self.ubuf, []
        try: spk = self.spk.identify(utter_audio(frames))
        except Exception as e: logf("声纹识别失败", repr(e)); spk = {"level": "stranger", "name": "没认出", "score": None}
        lv = spk.get("level")
        so, v = getattr(self.spk, "last_owner", None), getattr(self.spk, "last_v", None)
        others = getattr(self, "iv_others", [])
        how = ""
        if so is not None and v is not None and len(others) >= 2 and 0.40 <= so < 0.80:
            import numpy as np
            si = sorted((float(v @ o) for o in others), reverse=True)[:3]; si = sum(si) / len(si)
            lv = "boss" if so >= si + 0.03 else "stranger"; how = "相对：像你 %.2f / 像面试官 %.2f" % (so, si)
            spk = dict(spk, level=lv, name=OWNER if lv == "boss" else "面试官", score=round(so, 2))
        elif lv == "maybe" and (self.QEND.search(text) or self.QANY.search(text) or getattr(self, "iv_buf", None)):
            lv = "stranger"      # 认不准时：像问句，或者面试官上半句还攒着没发（“那你说一下，……”）→ 当面试官
        if v is not None and so is not None and lv not in ("boss", "maybe") and so < 0.45:
            self.iv_others = (others + [v])[-12:]          # 有把握是面试官的句子：攒成这场面试官的声音样本
        if how: logf("voicemate 面试 声纹", how, "→", "你" if lv == "boss" else "面试官", text[:20])
        if lv in ("boss", "maybe"):
            if getattr(self, "iv_buf", None): self._iv_cancel(); self._iv_flush()     # 他开始答了：先把攒着的题发出去
            self.ui("me", (text, spk)); self.link.send({"t": "text", "who": "me", "text": text, "spk": spk})
        elif self.iv["online"]:
            self.ui("iv_side", (text, spk))
        else:
            self._iv_question(text, spk)

    # ----- 听 -----
    def feed(self, frame):
        if self.enrolling:
            self.enroll_buf.append(frame); return
        self.ubuf.append(frame)
        if len(self.ubuf) > 16000 * 15 // max(1, len(frame)): del self.ubuf[:len(self.ubuf) // 3]
        self.asr.feed(frame)

    STOPW = re.compile(r"停|等等|等一下|等会|别说了|打住|好了好了|闭嘴|安静")

    def echo_window(self):
        """助理在出声，或刚出完声 1.5 秒内（识别结果比声音晚到）：这时麦克风里很可能是自己的回声。"""
        if self.iv: return False          # 面试模式不出声，也就没有回声：这里的规则一律不管面试模式（组长 12-29）
        return self.player.playing or time.time() - self.player.last_audio < 1.5 or time.time() - self.speak_end < 1.2

    def is_echo(self, text):
        """外放时麦克风会收到助理自己的声音。12-29 改：回声常被识别成“扬征”“三生无”这种乱字，
        原来只看和回复重合 60% 拦不住，助理一句话里把自己打断几次（老板听到卡顿、咔哒声）。
        现在出声期间：叫停的话（停/等一下/别说了…）照停；不到 4 个字的一律不算插话；4 字以上和回复重合一半以上算回声。"""
        if not self.echo_window(): return False
        t, ref = norm(text), norm(self.spoken)
        if self.STOPW.search(t): return False
        if len(t) < 4:
            if t and t != getattr(self, "_short_last", ""): logf("voicemate 出声时短片段不算插话", t); self._short_last = t
            return True
        echo = bool(ref) and sum(c in ref for c in t) / len(t) >= 0.5
        if echo and t != getattr(self, "_short_last", ""): logf("voicemate 出声时像回声不算插话", t[:20]); self._short_last = t
        return echo

    def interrupt(self, why="", heard=""):
        logf("voicemate interrupt", why, "听到:", heard[:30], "cue", self.cue_id, "出声中" if self.player.playing else "")
        if self.cue_id is not None: self.drop.add(self.cue_id)
        self.player.stop()
        if self.tts: self.tts.cancel(); self.tts = None
        self.ui("interrupt", why)

    def on_partial(self, text):
        if not text or self.is_echo(text): return
        if self.player.playing or self.tts: self.interrupt("你一开口我就停", text)
        if self.iv and not self.iv["online"]: self._iv_cancel(2.5); self.iv_partial = text      # 线下：麦克风又有人开口，先别急着发题
        self.ui("partial", ("听到" if self.iv else "我", text))

    def on_final(self, text):
        text = text.strip()
        if self.iv:
            if text: self._iv_mic(text)
            return
        if not text or self.is_echo(text): return
        echo_win = self.echo_window()
        frames, self.ubuf = self.ubuf, []
        try: spk = self.spk.identify(utter_audio(frames))
        except Exception as e: logf("声纹识别失败", repr(e)); spk = {"level": "stranger", "name": "没认出", "score": None}
        if echo_win and OWNER in self.spk.prints and spk.get("level") not in ("boss", "maybe") and not self.STOPW.search(norm(text)):
            logf("voicemate 出声时听到非老板声音，当回声丢掉", text[:20], spk.get("level"), spk.get("score"))
            self.ui("status", "没认出是你的声音（可能是我自己的回声），这句没处理：“%s”——是你说的就再说一遍或打字" % text[:15])
            return
        if self.player.playing or self.tts: self.interrupt("", text)
        self.t_user_end, self.t_first_audio = time.time(), None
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
        if self.iv:                                   # 面试中打字：当成要提词器回答的问题/提示
            return self._iv_question("（%s打字补充）" % OWNER + text, spk)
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
        if t == "started":
            self.cur_call, self.drop = m.get("call"), set(); return
        if t.startswith("cue_") and "call" in m and m["call"] != self.cur_call:
            logf("voicemate 丢弃上一通的回答", t, m.get("call"), m.get("id")); return
        if t in ("cue_start", "cue_end"): logf("voicemate", t, m.get("id"), "dropped" if m.get("id") in self.drop else "")
        if t == "cue_start" and self.iv:
            self.cue_id, self.reply, self.show = m["id"], "", ""
            self.player.stop(); self.tts = None
            self.ui("card_start", (m["id"], m.get("q", "")))
        elif t == "cue_start":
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
            if self.iv and self.t_q_end and self.show.strip():
                lat, self.t_q_end = time.time() - self.t_q_end, None
                logf("voicemate 面试 latency 面试官说完→出字 %.2fs" % lat); self.ui("latency_iv", lat)
            if self.tts and m["d"] and not self.iv: self.tts.feed(m["d"])
            if self.iv: self.ui("card", (m["id"], self.show))
            else: self.ui("reply", self.show)
        elif t == "cue_end" and m["id"] not in self.drop:
            if self.tts: self.tts.finish(); self.tts = None
            self.speak_end = time.time() + 2
            self.ui("reply_done", self.show)
        elif t in ("confirm", "card_done"): self.ui(t, m)
        elif t == "detail": self.ui("detail", (m.get("title", "详细"), m.get("text", "")))
        elif t == "screen_req": threading.Thread(target=self._shot, daemon=True).start()
        elif t == "browser_req": threading.Thread(target=self._browser, daemon=True).start()
        elif t == "actlog": self.ui("actlog", m.get("items") or [])
        elif t == "vi_opts": self.ui("vi_opts", m)
        elif t == "cue_open" and self.iv:
            if getattr(self, "t_q_open", None):
                lat, self.t_q_open = time.time() - self.t_q_open, None
                logf("voicemate 面试 先念 latency %.2fs" % lat); self.ui("latency_open", lat)
            self.ui("card_open", (m.get("q", ""), m.get("text", "")))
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
        bar = self.bar = tk.Frame(r, bg="#f7f9fc"); bar.pack(fill="x", padx=8, pady=6)
        self.btn = tk.Button(bar, text="⏸ 暂停聆听", command=self.toggle, width=10); self.btn.pack(side="left")
        tk.Button(bar, text="■ 别说了", command=lambda: self.core.interrupt("已停"), width=8).pack(side="left", padx=4)
        self.ivbtn = tk.Button(bar, text="🎤 面试模式", command=self.iv_toggle, width=10, fg="#1f4e9c"); self.ivbtn.pack(side="left", padx=4)
        self.againbtn = tk.Button(bar, text="换个说法", command=lambda: self.core.link.send({"t": "again"}), width=8)
        self.forcebtn = tk.Button(bar, text="⚡ 出答案 (F8)", command=lambda: self.core.force(), width=13, bg="#ef6c00", fg="white",
                                  font=("Microsoft YaHei", 10, "bold"))
        self.ivwarn = tk.Label(r, text="⚠ 面试模式：小安不出声，只在这里出字。线上面试共享屏幕时，对方会看到这个窗口。", fg="#c62828", bg="#fde7e7",
                               font=("Microsoft YaHei", 9, "bold"), anchor="w", padx=8)
        self.ivdlg, self.geo0 = None, None
        self.vp_hint = tk.Label(r, text="", fg="#7a4b00", bg="#fff4d6", font=("Microsoft YaHei", 9), anchor="w", padx=8, wraplength=int(560 * r.winfo_fpixels("1i") / 96.0), justify="left")
        tk.Checkbutton(bar, text="保存文字记录", variable=self.save, bg="#f7f9fc").pack(side="left", padx=6)
        tk.Button(bar, text="动作记录", command=self.show_log, width=8).pack(side="right")
        tk.Button(bar, text="登记声纹", command=self.enroll_dialog, width=8).pack(side="right", padx=4)
        self.actlog, self.card_id = [], None
        self.big = tk.Label(r, text=CONNECTING, font=("Microsoft YaHei", 15, "bold"),
                            fg="#1a2b4c", bg="#eaf1fb", justify="left", anchor="nw", wraplength=int(520 * s), padx=10, pady=8)
        self.big.pack(fill="x", padx=8)
        self.vp_warn = tk.Label(r, text="⚠ 尚未登记老板声纹，认不出的人按老板处理（点右上「登记声纹」登记老板本人）", fg="#c62828", bg="#fde7e7",
                                font=("Microsoft YaHei", 10, "bold"), anchor="w", padx=8)
        self.brain_warn = tk.Label(r, fg="white", bg="#c62828", font=("Microsoft YaHei", 12, "bold"), anchor="w", justify="left",
                                   wraplength=int(520 * s), padx=8, pady=4)
        self.disc_since = time.time()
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
        # 面试模式的卡片流：每题一张卡（面试官原话小字 + 建议回答大字），新卡追加在下面，旧卡不丢
        self.cardbox = tk.Text(r, wrap="word", relief="flat", bg="#ffffff", padx=8, pady=4, spacing1=2, cursor="arrow")
        self.cardbox.tag_config("q", font=("Microsoft YaHei", 10), foreground="#8a6d3b")
        self.cardbox.tag_config("a", font=("Microsoft YaHei", 15, "bold"), foreground="#1a2b4c")
        self.cardbox.tag_config("ph", font=("Microsoft YaHei", 10), foreground="#9aa5b5")
        self.cardbox.tag_config("op", font=("Microsoft YaHei", 14), foreground="#2e7d32")
        self.cardbox.tag_config("new", background="#eaf1fb")
        self.cardbox.tag_config("sep", font=("Microsoft YaHei", 4), foreground="#dde3ea")
        self.cardbox.bind("<MouseWheel>", lambda e: setattr(self, "user_scroll_t", time.time()))
        self.cards, self.card_n, self.user_scroll_t = [], 0, 0.0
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
        self.core.listen_ok = lambda: self.listening
        self.stop_cap = threading.Event()
        def sink(frame, info):
            if info is not None: self.ev.put(("status", "麦克风：" + info)); return
            if self.listening: self.core.feed(frame)
        if not DRY: threading.Thread(target=capture, args=("me", sink, self.stop_cap), daemon=True).start()
        r.protocol("WM_DELETE_WINDOW", self.quit)
        r.after(500, self.vp_check)
        r.after(1000, self.brain_check)
        r.after(40, self.poll)

    def toggle(self):
        self.listening = not self.listening
        self.btn.config(text="⏸ 暂停聆听" if self.listening else "▶ 继续聆听")
        self.status.config(text="在听" if self.listening else "已暂停聆听（麦克风不送识别）")

    @staticmethod
    def label(spk):
        spk = spk or {}
        lv, sc = spk.get("level"), spk.get("score")
        if lv == "typed": return OWNER + "（打字）"
        if lv in (None, "unenrolled"): return "我"
        nm = {"boss": OWNER, "maybe": OWNER + "?", "known": spk.get("name", "")}.get(lv, spk.get("name") or "陌生人")
        return nm + (" %.2f" % sc if isinstance(sc, (int, float)) else "")

    def line(self, who, text, spk=None):
        if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
        head = (self.label(spk) if who == "me" else "面试官" if who == "iv" else "建议回答" if self.core.iv else "小安") + "："
        tag = "other" if who == "iv" else "bot" if who != "me" else ("me" if (spk or {}).get("level") in (None, "unenrolled", "boss", "typed") else "other")
        text = SENS_RE.sub(r"\1***", text)        # 网址里的登录凭证参数不显示、不存
        self.txt.insert("end", head + text + "\n", tag); self.txt.see("end")
        if self.save.get():
            os.makedirs(REC_DIR, exist_ok=True)
            with open(os.path.join(REC_DIR, time.strftime("%Y%m%d") + ".txt"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + head + text + "\n")

    # ----- 面试模式 -----
    def iv_toggle(self):
        if self.core.iv:
            self.core.stop_interview(); self.iv_layout(False); return
        if self.ivdlg is not None and self.ivdlg.winfo_exists():
            self.ivdlg.lift(); return
        self.iv_dialog()

    def iv_dialog(self):
        tk = self.tk
        from tkinter import ttk
        w = self.ivdlg = tk.Toplevel(self.root); w.title("面试模式：开始前填一下"); w.attributes("-topmost", True); w.configure(bg="#f7f9fc")
        f = ("Microsoft YaHei", 10)
        def lab(t): tk.Label(w, text=t, bg="#f7f9fc", font=f, anchor="w").pack(fill="x", padx=10, pady=(6, 0))
        lab("岗位 / JD（可选预置的，也可以在下面贴 JD 原文）：")
        self.iv_jd = ttk.Combobox(w, values=["（不选）"], state="readonly", font=f); self.iv_jd.current(0); self.iv_jd.pack(fill="x", padx=10)
        jdt = tk.Text(w, height=5, font=f, wrap="word", relief="solid", bd=1); jdt.pack(fill="x", padx=10, pady=(4, 0))
        lab("用哪份简历（投这个岗位时发的那份）：")
        self.iv_cv = ttk.Combobox(w, values=["通用简历"], state="readonly", font=f); self.iv_cv.current(0); self.iv_cv.pack(fill="x", padx=10)
        lab("补充说明（公司、第几轮、想重点讲的经历等，可不填）：")
        note = tk.Text(w, height=3, font=f, wrap="word", relief="solid", bd=1); note.pack(fill="x", padx=10)
        online = tk.BooleanVar(value=False)
        lab("面试形式：")
        tk.Radiobutton(w, text="线下面对面（只用麦克风；认出是你就当你在答，别人的声音当面试官提问）", variable=online, value=False, bg="#f7f9fc", font=f, anchor="w", justify="left").pack(fill="x", padx=16)
        tk.Radiobutton(w, text="线上视频/语音（面试官的声音从电脑播放出来，直接录电脑声音；麦克风只认你）", variable=online, value=True, bg="#f7f9fc", font=f, anchor="w", justify="left").pack(fill="x", padx=16)
        warn = "小安全程不出声，回答只显示在窗口里。线上面试共享屏幕时对方会看到这个窗口。"
        if OWNER not in self.core.spk.prints: warn = "还没登记你的声纹：线下面试分不清谁在说话，建议先点「登记声纹」。" + warn
        tk.Label(w, text=warn, fg="#c62828", bg="#f7f9fc", font=("Microsoft YaHei", 9, "bold"), wraplength=520, justify="left").pack(fill="x", padx=10, pady=6)
        aid = tk.BooleanVar(value=False)
        tk.Checkbutton(w, text="这场面试没有规定禁止使用外部辅助（规定禁止的面试和笔试不要开，只做赛前练习）", variable=aid,
                       bg="#f7f9fc", font=f, wraplength=520, justify="left", anchor="w").pack(fill="x", padx=10)
        st = tk.Label(w, text="", fg="#c62828", bg="#f7f9fc", font=f); st.pack(fill="x", padx=10)
        def go():
            if not aid.get(): st.config(text="先确认上面这一条再开始"); return
            jd = self.iv_jd.get()
            opts = {"jd": "" if jd == "（不选）" else jd, "jd_text": jdt.get("1.0", "end").strip(),
                    "resume": self.iv_cv.get(), "note": note.get("1.0", "end").strip()}
            w.destroy(); self.ivdlg = None
            self.core.start_interview(opts, online.get()); self.iv_layout(True)
        tk.Button(w, text="开始面试", command=go, width=14, bg="#1f4e9c", fg="white").pack(pady=(0, 10))
        self.iv_filled = False
        def ask(n=0):                                  # 大脑刚连上时可能还没通：没拿到列表就隔一会儿再要
            if self.iv_filled or n > 20 or self.ivdlg is not w or not w.winfo_exists(): return
            self.core.link.send({"t": "vi_opts"}); self.root.after(1500, ask, n + 1)
        ask()

    def iv_fill(self, m):
        if self.ivdlg is None or not self.ivdlg.winfo_exists(): return
        self.iv_filled = True
        self.iv_jd.config(values=["（不选）"] + list(m.get("jds") or []))
        self.iv_cv.config(values=list(m.get("resumes") or ["通用简历"]))

    def iv_layout(self, on):
        r, s = self.root, self.root.winfo_fpixels("1i") / 96.0
        if on:
            self.geo0 = r.geometry()
            w, h = int(620 * s), int(420 * s)
            r.geometry("%dx%d+%d+0" % (w, h, (r.winfo_screenwidth() - w) // 2))      # 屏幕正上方，挨着摄像头，念的时候不明显低头
            r.title("面试提词（小安不出声）"); r.attributes("-topmost", True)
            self.big.config(font=("Microsoft YaHei", 16, "bold"), wraplength=int(580 * s),
                            text="面试模式已开：面试官一说完，建议回答出现在这里，照着念就行。")
            self.ivwarn.pack(fill="x", padx=8, pady=(0, 2), before=self.big)
            self.ivbtn.config(text="■ 结束面试", fg="#c62828"); self.againbtn.pack(side="left", padx=4, after=self.ivbtn)
            self.forcebtn.pack(side="left", padx=4, after=self.againbtn)
            self.big.pack_forget(); self.txt.pack_forget()
            self.cardbox.config(state="normal"); self.cardbox.delete("1.0", "end"); self.cards = []
            self.cardbox.insert("end", "面试官一问完，建议回答出现在这里；连着问几句也都保留。听完了它还没出，就按 F8 或「出答案」。\n", "ph")
            self.cardbox.config(state="disabled")
            self.cardbox.pack(fill="both", expand=True, padx=8, pady=4, after=self.ivwarn)
            self.hotkey_on()
        else:
            if self.geo0: r.geometry(self.geo0)
            r.title(OWN_TITLES[0])
            self.big.config(font=("Microsoft YaHei", 15, "bold"), wraplength=int(520 * s), text="面试模式已关，又能跟小安说话了。")
            self.ivwarn.pack_forget(); self.againbtn.pack_forget(); self.forcebtn.pack_forget(); self.hotkey_off()
            self.cardbox.pack_forget()
            self.big.pack(fill="x", padx=8, after=self.bar)
            self.txt.pack(fill="both", expand=True, padx=8, pady=6, after=self.big)
            self.ivbtn.config(text="🎤 面试模式", fg="#1f4e9c")

    # ----- 卡片流 -----
    def _card_add(self, q, ans, tag):
        cb = self.cardbox; cb.config(state="normal")
        n = self.card_n; self.card_n += 1
        if not self.cards: cb.delete("1.0", "end")
        base = cb.index("end-1c")
        parts = [("面试官：", "q"), (q, "q"), ("\n", ""), (ans, (tag, "new")), ("\n", ""), ("────────\n", "sep")]
        offs, o = [], 0
        for txt, tg in parts:
            offs.append(o); cb.insert("end", txt, tg); o += len(txt)
        mk = lambda name, off, g: (cb.mark_set("%s%d" % (name, n), "%s+%dc" % (base, off)), cb.mark_gravity("%s%d" % (name, n), g))
        mk("cs", 0, "left"); mk("qs", offs[1], "left"); mk("qe", offs[2], "right"); mk("as", offs[3], "left"); mk("ae", offs[4], "right"); mk("ce", o, "left")
        for c in self.cards: cb.tag_remove("new", "as%d" % c["n"], "ae%d" % c["n"])
        cb.config(state="disabled")
        card = {"n": n, "q": q, "cid": None, "sent": False, "t": time.time()}
        self.cards.append(card); self._card_scroll(card)
        return card

    def _card_replace(self, card, which, text, tags):
        cb = self.cardbox; cb.config(state="normal")
        n = card["n"]; cb.delete("%ss%d" % (which, n), "%se%d" % (which, n)); cb.insert("%ss%d" % (which, n), text, tags)
        cb.config(state="disabled")

    def _card_scroll(self, card):
        """新卡出现：上一张还留在顶上 6 秒（老板可能正念着），之后再翻到新卡；老板自己滚过就不抢。"""
        cb, i = self.cardbox, self.cards.index(card)
        if time.time() - self.user_scroll_t < 8: return
        prev = self.cards[i - 1] if i > 0 else None
        cb.yview("cs%d" % (prev or card)["n"])
        if prev:
            def later(n=card["n"]):
                if time.time() - self.user_scroll_t >= 8 and self.cards and self.cards[-1]["n"] == n: cb.yview("cs%d" % n)
            self.root.after(6000, later)

    def card_q(self, text):
        text = text.replace("（%s打字补充）" % OWNER, "（你打的字）", 1)
        open_ = [c for c in self.cards if not c["sent"] and c["cid"] is None]
        if open_:
            c = open_[-1]; c["q"] += " " + text; self._card_replace(c, "q", c["q"], "q")
        else:
            self._card_add(text, "（在听…）", "ph")

    def card_sent(self):
        for c in self.cards:
            if not c["sent"] and c["cid"] is None:
                c["sent"] = True; self._card_replace(c, "a", "（在想…）", ("ph", "new"))

    def card_drop(self, fail=False):
        for c in [c for c in self.cards if not c["sent"] and c["cid"] is None]:
            if fail: self._card_replace(c, "a", "（大脑没连上，这题没发出去）", ("ph",)); c["sent"] = True; continue
            cb = self.cardbox; cb.config(state="normal"); cb.delete("cs%d" % c["n"], "ce%d" % c["n"]); cb.config(state="disabled")
            self.cards.remove(c)

    def card_start(self, cid, q):
        """一题开始出字：认领等着的卡（大脑把连着问的几句合成一题时，几张卡合成一张）。"""
        wait = [c for c in self.cards if c["cid"] is None and c["sent"]]
        nq = norm(q)
        mine = [c for c in wait if norm(c["q"]) and norm(c["q"]) in nq] or wait[:1]
        if not mine:
            c = self._card_add(q or "（继续）", "", "a"); c["sent"] = True; mine = [c]
        head = mine[0]
        for c in mine[1:]:
            head["q"] += " / " + c["q"]
            cb = self.cardbox; cb.config(state="normal"); cb.delete("cs%d" % c["n"], "ce%d" % c["n"]); cb.config(state="disabled")
            self.cards.remove(c)
        if len(mine) > 1: self._card_replace(head, "q", head["q"], "q")
        head["cid"] = cid

    def _card_find(self, q):
        nq = norm(q)
        for c in reversed(self.cards):
            if norm(c["q"]) and norm(c["q"]) in nq: return c
        return None

    def card_open(self, q, text):
        """快模型先出的一句：正式回答还没出字时先显示，给老板马上能念的一句。"""
        c = self._card_find(q)
        if not c or c.get("ans"): return
        c["op"] = text.strip()
        self._card_replace(c, "a", "先念：" + c["op"], ("op", "new"))

    def card_set(self, cid, text):
        for c in self.cards:
            if c["cid"] == cid:
                c["ans"] = text
                if text.strip().startswith("（闲聊"):          # 旁边人的闲聊：折成一行小字，不占地方
                    self._card_replace(c, "a", "（像是旁边的闲聊，没出答案）", ("ph",)); return
                if c.get("op"): text = "先念：" + c["op"] + "\n" + text.strip()
                tags = ("a", "new") if c is self.cards[-1] or not any(x["cid"] is not None for x in self.cards[self.cards.index(c) + 1:]) else ("a",)
                self._card_replace(c, "a", SENS_RE.sub(r"\1***", text.strip()), tags); return

    def hotkey_on(self):
        """全局快捷键 F8 = 出答案（只在面试模式里占用 F8）。"""
        if getattr(self, "hk_tid", None): return
        def run():
            import ctypes, ctypes.wintypes as wt
            u, k = ctypes.windll.user32, ctypes.windll.kernel32
            self.hk_tid = k.GetCurrentThreadId()
            if not u.RegisterHotKey(None, 0xC0C, 0x4000, 0x77):
                logf("voicemate F8 注册失败（可能被别的程序占用）"); self.ev.put(("status", "F8 被别的程序占用了，用窗口上的「出答案」按钮")); self.hk_tid = None; return
            msg = wt.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312: self.ev.put(("force", None))
            u.UnregisterHotKey(None, 0xC0C)
        if not DRY: threading.Thread(target=run, daemon=True).start()

    def hotkey_off(self):
        tid, self.hk_tid = getattr(self, "hk_tid", None), None
        if tid:
            import ctypes; ctypes.windll.user32.PostThreadMessageW(tid, 0x0012, 0, 0)

    def vp_watch(self, spk):
        """老板说话的声纹分数一直贴着线：提示他在现在的环境下再登记一份（换房间、换麦克风后分数会掉）。"""
        if not spk or spk.get("level") not in ("boss", "maybe") or spk.get("score") is None: return
        self.vp_recent = (getattr(self, "vp_recent", []) + [spk["score"]])[-8:]
        r = self.vp_recent
        if len(r) >= 5 and sum(r) / len(r) < 0.70 and not getattr(self, "vp_hinted", False):
            self.vp_hinted = True
            self.vp_hint.config(text="你在现在这个环境下声纹分数偏低（最近平均 %.2f）：建议点「登记声纹」再登记一份（追加，不覆盖原来的）。" % (sum(r) / len(r)))
            self.vp_hint.pack(fill="x", padx=8, pady=(0, 2), after=self.ivwarn if self.core.iv else self.bar)

    def brain_check(self):
        """12-30：大脑起不来时只在底部小字里闪“正在连/断开重连”，面试模式下看不到，老板开会一小时没回答也没发现。
        现在连不上超过 8 秒，顶上挂一条红色横幅，连上自动消失。"""
        if self.core.link.connected.is_set():
            if self.disc_since is not None and getattr(self, "bw_shown", False): logf("voicemate 大脑连上，横幅撤下")
            self.disc_since = None
            if getattr(self, "bw_shown", False): self.brain_warn.pack_forget(); self.bw_shown = False
        else:
            if self.disc_since is None: self.disc_since = time.time()
            sec = int(time.time() - self.disc_since)
            if sec >= 8:
                self.brain_warn.config(text="⚠ 大脑没连上（已 %d 秒）：现在说的话、面试官的问题都不会有回答。正在自动重试；超过 1 分钟还这样，请在总控台找后勤。" % sec)
                if not getattr(self, "bw_shown", False):
                    self.brain_warn.pack(fill="x", padx=8, pady=(2, 2), after=self.bar); self.bw_shown = True
                    logf("voicemate 大脑没连上横幅", sec, "秒")
        self.root.after(1000, self.brain_check)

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
                    who, p = p if isinstance(p, tuple) else ("我", p)
                    self.txt.insert("end", who + "：" + p + "\n", "partial"); self.txt.see("end")
                elif k == "me":
                    self.line("me", *(p if isinstance(p, tuple) else (p, None)))
                    if isinstance(p, tuple): self.vp_watch(p[1])
                elif k == "ready":
                    if self.big.cget("text") == CONNECTING: self.big.config(text="连上了，直接说话就行，比如“今天有什么要我拍板的？”")
                elif k == "reply":
                    if self.core.iv and p.strip().startswith("（等他说完"): self.status.config(text="（面试官好像还没说完，等他说完再出回答）")
                    else: self.big.config(text=SENS_RE.sub(r"\1***", p))
                elif k == "reply_done":
                    if not (self.core.iv and p.strip().startswith("（等他说完")): self.line("bot", p.strip())
                elif k == "interrupt" and p: self.big.config(text="（" + p + "）")
                elif k == "detail":
                    self.txt.insert("end", "——%s——\n%s\n——————\n" % p, "detail"); self.txt.see("end")
                elif k == "confirm": self.show_card(p)
                elif k == "card_done": self.card_done(p)
                elif k == "actlog": self.actlog = p; self.fill_log()
                elif k == "card_q": self.card_q(p)
                elif k == "card_sent": self.card_sent()
                elif k == "card_drop": self.card_drop()
                elif k == "card_fail": self.card_drop(fail=True)
                elif k == "card_start": self.card_start(*p)
                elif k == "card": self.card_set(*p)
                elif k == "card_open": self.card_open(*p)
                elif k == "force": self.core.force()
                elif k == "iv_q":
                    if (p[1] or {}).get("level") == "typed": self.line("me", p[0].replace("（%s打字补充）" % OWNER, "", 1), p[1])
                    else: self.line("iv", *p)
                elif k == "iv_side": self.status.config(text="麦克风里听到别人说话（线上面试以电脑声音为准，没当成提问）：" + p[0][:30])
                elif k == "vi_opts": self.iv_fill(p)
                elif k == "latency_iv": self.lat = "上一题：面试官说完→出字 %.1f 秒" % p; self.status.config(text=self.lat)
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

def ivtest(enroll_wav, mic_wav, lb_wav=None):
    """面试模式自测（不开麦克风、不出声、不弹窗）：enroll_wav 登记成“老板”（存临时声纹文件），
    mic_wav 当麦克风，lb_wav（可选，给了就是线上面试）当电脑播放的声音；打印每题延迟和回答。"""
    import numpy as np, wave
    assert os.environ.get("VOICEMATE_VP"), "要设 VOICEMATE_VP 指到临时文件，别碰正式声纹"
    if os.environ.get("VM_TEST_SOCK"):     # 连 mini 上单独起的测试大脑，不碰老板正在用的那个
        CONF.update(remote_sock=os.environ["VM_TEST_SOCK"], local_port=47392, remote_cmd="echo callcue brain ready; cat")
    rd = lambda p: np.frombuffer((lambda w: w.readframes(w.getnframes()))(wave.open(p)), np.int16).astype(np.float32) / 32768
    mic = rd(mic_wav); lb = rd(lb_wav) if lb_wav else None
    if lb is not None:
        n = max(len(mic), len(lb)); mic = np.pad(mic, (0, n - len(mic))); lb = np.pad(lb, (0, n - len(lb)))
    lats, lv, q_t = [], [0.0], [0.0]
    def ui(k, p):
        if k == "iv_q": q_t[0] = lv[0]; print("面试官：", p[0])
        elif k == "me": print(OWNER + "（%s %.2f）：" % (p[1].get("level"), p[1].get("score") or 0), p[0])
        elif k == "iv_side": print("（麦克风里的别人，忽略）", p[0])
        elif k == "card_start": print("  ▶ 新卡（回答这些问题）:", p[1])
        elif k == "latency_open": print("   先念一句出来 %.2fs（识别出句起）" % p)
        elif k == "card_drop": print("  （纯附和，不出卡）")
        elif k == "reply_done": print("  建议回答：", p.replace("\n", " ⏎ "))
        elif k == "latency_iv":
            tot = time.time() - q_t[0]; lats.append((tot, p)); print("   面试官说完→出字 %.2fs（识别出句→出字 %.2fs）" % (tot, p))
    core = Core(ui, mute=True)
    while core.spk.ex is None: time.sleep(0.2)
    print("登记：", core.spk.enroll(OWNER, rd(enroll_wav)))
    core.link.connected.wait(60); time.sleep(3)
    core.start_interview({"jd": "量化研究实习", "resume": "通用简历", "note": "自测"}, lb is not None, capture_lb=False)
    time.sleep(4)
    while not core.asr.ok or (core.lb and not core.lb[1].ok): time.sleep(0.2)
    t0 = time.time()
    for i in range(0, len(mic) - cc.FRAME, cc.FRAME):
        while time.time() < t0 + i / cc.SR: time.sleep(0.004)
        fr = mic[i:i + cc.FRAME]; core.feed(fr)
        e = float(np.sqrt(np.mean(fr * fr)))
        if lb is not None:
            fl = lb[i:i + cc.FRAME]; core.lb[1].feed(fl); e = max(e, float(np.sqrt(np.mean(fl * fl))))
        if e > 0.01: lv[0] = time.time()
    for _ in range(300):
        z = np.zeros(cc.FRAME, np.float32); core.feed(z)
        if core.lb: core.lb[1].feed(z)
        time.sleep(0.03)
    if lats: print("面试官说完→出字 平均 %.2fs，最慢 %.2fs（%d 题）" % (sum(a for a, _ in lats) / len(lats), max(a for a, _ in lats), len(lats)))
    core.stop_interview(); time.sleep(1); core.close()

if __name__ == "__main__":
    import numpy, soundcard        # noqa: 主线程先 import（COM）
    import warnings; warnings.filterwarnings("ignore")
    if "--ivtest" in sys.argv:        # 面试模式自测：声纹存临时文件，不碰正式的
        import tempfile
        os.environ["VOICEMATE_VP"] = os.path.join(tempfile.mkdtemp(), "vp.json"); globals()["VP_FILE"] = os.environ["VOICEMATE_VP"]
        ivtest(*sys.argv[sys.argv.index("--ivtest") + 1:]); sys.exit(0)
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
            if "--ivdry" in sys.argv:          # 面试模式界面自测：对话框也建成隐藏的，不在屏幕上出现
                T0 = app.tk.Toplevel
                class HiddenTop(T0):
                    def __init__(self, *a, **k): T0.__init__(self, *a, **k); self.withdraw()
                app.tk.Toplevel = HiddenTop
                def walk(w):
                    yield w
                    for c in w.winfo_children(): yield from walk(c)
                def iv_open():
                    app.iv_toggle(); d = app.ivdlg
                    for wd in list(walk(d)):
                        if wd.winfo_class() == "Checkbutton": wd.invoke()
                    app.root.after(8000, iv_go)
                def iv_go():
                    logf("voicemate ivdry", "岗位可选", len(app.iv_jd.cget("values")), "简历可选", len(app.iv_cv.cget("values")))
                    app.iv_jd.set("量化研究实习")
                    for wd in list(walk(app.ivdlg)):
                        if wd.winfo_class() == "Button" and wd.cget("text") == "开始面试": wd.invoke(); break
                    logf("voicemate ivdry", "开始后 标题", app.root.title(), "窗口", app.root.geometry(), "面试中", bool(app.core.iv))
                    app.root.after(4000, lambda: (app.entry.insert("1.0", "你为什么想做量化研究？"), app.send_text()))
                    app.root.after(5500, lambda: (app.entry.insert("1.0", "那你说说什么是 IC？"), app.send_text()))
                    app.root.after(7000, lambda: (app.entry.insert("1.0", "好的"), app.send_text()))
                    app.root.after(16000, iv_end)
                def iv_end():
                    logf("voicemate ivdry", "卡片数", len(app.cards), "卡片流:", app.cardbox.get("1.0", "end").replace("\n", "⏎")[:600])
                    app.iv_toggle(); logf("voicemate ivdry", "结束后 标题", app.root.title(), "面试中", bool(app.core.iv))
                app.root.after(6000, iv_open)
            else:
                app.root.after(9000, typed)
            orig = app.line
            def line(who, text, spk=None):
                logf("voicemate dry 对话", app.label(spk) if who == "me" else "面试官" if who == "iv" else "小安", text.replace("\n", "⏎")[:120]); orig(who, text, spk)
            app.line = line
            app.root.after(32000 if "--ivdry" in sys.argv else 20000, done)
        app.root.mainloop()
