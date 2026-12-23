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

def norm(t):
    return re.sub(r"[\s，。！？、,.!?：:；;“”\"'…~—-]", "", t)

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
            self.link.send({"t": "start", "mode": "assistant", "background": ""})
            time.sleep(1.5)
            for t in self.backlog: self.link.send({"t": "text", "who": "me", "text": t})
            self.backlog = []
        self.link.after_connect = lambda: threading.Thread(target=on_conn, daemon=True).start()
        self.asr = AliyunASR(self.key, self.on_partial, self.on_final, lambda s: ui("status", s))

    # ----- 听 -----
    def feed(self, frame):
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
        self.ui("me", text)
        if not self.link.send({"t": "text", "who": "me", "text": text}):
            self.backlog.append(text); self.ui("status", "还在连大脑，这句话连上后马上回答"); return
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
            self.cue_id, self.reply = m["id"], ""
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
            if self.tts: self.tts.feed(m["d"])
            self.ui("reply", self.reply)
        elif t == "cue_end" and m["id"] not in self.drop:
            if self.tts: self.tts.finish(); self.tts = None
            self.speak_end = time.time() + 2
            self.ui("reply_done", self.reply)
        elif t in ("confirm", "card_done"): self.ui(t, m)
        elif t == "screen_req": threading.Thread(target=self._shot, daemon=True).start()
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
        r.geometry("%dx%d+60+60" % (int(560 * s), int(640 * s))); r.configure(bg="#f7f9fc")
        self.listening = True
        self.save = tk.BooleanVar(value=True)
        bar = tk.Frame(r, bg="#f7f9fc"); bar.pack(fill="x", padx=8, pady=6)
        self.btn = tk.Button(bar, text="⏸ 暂停聆听", command=self.toggle, width=10); self.btn.pack(side="left")
        tk.Button(bar, text="■ 别说了", command=lambda: self.core.interrupt("已停"), width=8).pack(side="left", padx=4)
        tk.Checkbutton(bar, text="保存文字记录", variable=self.save, bg="#f7f9fc").pack(side="left", padx=6)
        tk.Button(bar, text="动作记录", command=self.show_log, width=8).pack(side="right")
        self.actlog, self.card_id = [], None
        self.big = tk.Label(r, text="直接说话就行，比如“今天有什么要我拍板的？”", font=("Microsoft YaHei", 15, "bold"),
                            fg="#1a2b4c", bg="#eaf1fb", justify="left", anchor="nw", wraplength=int(520 * s), padx=10, pady=8)
        self.big.pack(fill="x", padx=8)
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
        self.txt.tag_config("me", foreground="#555"); self.txt.tag_config("bot", foreground="#1f4e9c"); self.txt.tag_config("partial", foreground="#aab")
        foot = tk.Frame(r, bg="#f7f9fc"); foot.pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        tk.Label(foot, text="建议戴耳机（外放时也能用，但偶尔会把自己的声音当成你在说话）。默认不录音。", fg="#888", bg="#f7f9fc",
                 font=("Microsoft YaHei", 9)).pack(anchor="w")
        self.status = tk.Label(foot, text="", fg="#555", bg="#f7f9fc", font=("Microsoft YaHei", 9), anchor="w"); self.status.pack(fill="x")
        self.lat = ""
        self.core = Core(lambda k, p: self.ev.put((k, p)))
        self.stop_cap = threading.Event()
        def sink(frame, info):
            if info is not None: self.ev.put(("status", "麦克风：" + info)); return
            if self.listening: self.core.feed(frame)
        if not DRY: threading.Thread(target=capture, args=("me", sink, self.stop_cap), daemon=True).start()
        r.protocol("WM_DELETE_WINDOW", self.quit)
        r.after(40, self.poll)

    def toggle(self):
        self.listening = not self.listening
        self.btn.config(text="⏸ 暂停聆听" if self.listening else "▶ 继续聆听")
        self.status.config(text="在听" if self.listening else "已暂停聆听（麦克风不送识别）")

    def line(self, who, text):
        if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
        self.txt.insert("end", ("我：" if who == "me" else "小安：") + text + "\n", "me" if who == "me" else "bot"); self.txt.see("end")
        if self.save.get():
            os.makedirs(REC_DIR, exist_ok=True)
            with open(os.path.join(REC_DIR, time.strftime("%Y%m%d") + ".txt"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + ("我：" if who == "me" else "小安：") + text + "\n")

    def poll(self):
        try:
            while True:
                k, p = self.ev.get_nowait()
                if k == "status": self.status.config(text=(p + ("　" + self.lat if self.lat else ""))[:100])
                elif k == "partial":
                    if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
                    self.txt.insert("end", "我：" + p + "\n", "partial"); self.txt.see("end")
                elif k == "me": self.line("me", p)
                elif k == "reply": self.big.config(text=p)
                elif k == "reply_done": self.line("bot", p.strip())
                elif k == "interrupt" and p: self.big.config(text="（" + p + "）")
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
            self.card_hint.config(text="%s：只能点按钮确认，口头确认无效" % (m.get("why") or "红线动作"), fg="#c62828")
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
    if "--shot" in sys.argv:          # 自测：截一张存到 %TEMP%\vm_shot.jpg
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
                app.card_done({"id": "x", "result": "已执行"}); app.show_log(); app.fill_log()
                logf("voicemate dry", "OK 界面已建好，大脑" + ("在线" if app.core.link.connected.is_set() else "未连上"), "状态:", app.status.cget("text")[:60])
                app.quit()
            app.root.after(20000, done)
        app.root.mainloop()
