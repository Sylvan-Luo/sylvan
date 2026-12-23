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
                with sc.default_speaker().player(samplerate=TTS_SR, channels=1, blocksize=1200) as p:
                    while True:
                        g, pcm = self.q.get()
                        if g != self.gen: continue
                        a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
                        for i in range(0, len(a), 1200):            # 50ms 一片，打断时最多再响 50ms
                            if g != self.gen: break
                            p.play(a[i:i + 1200]); self.last_audio = time.time()
            except Exception as e:
                logf("player", repr(e)); time.sleep(1)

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
        self.link.after_connect = lambda: self.link.send({"t": "start", "mode": "assistant", "background": ""})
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

    def interrupt(self, why=""):
        if self.cue_id is not None: self.drop.add(self.cue_id)
        self.player.stop()
        if self.tts: self.tts.cancel(); self.tts = None
        self.ui("interrupt", why)

    def on_partial(self, text):
        if not text or self.is_echo(text): return
        if self.player.playing or self.tts: self.interrupt("你一开口我就停")
        self.ui("partial", text)

    def on_final(self, text):
        text = text.strip()
        if not text or self.is_echo(text): return
        if self.player.playing or self.tts: self.interrupt("")
        self.t_user_end, self.t_first_audio = time.time(), None
        self.ui("me", text)
        self.link.send({"t": "text", "who": "me", "text": text})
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
        if t == "cue_start":
            self.cue_id, self.reply = m["id"], ""
            self.player.stop(); gen = self.player.gen
            for _ in range(40):                       # 预建的连接最多再等 0.4 秒
                if getattr(self, "pre", None) is not None: break
                time.sleep(0.01)
            pre, self.pre = getattr(self, "pre", None), None
            if pre and not pre[0].dead:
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
        elif t == "status": self.ui("status", m["msg"])
        elif t == "err": self.ui("status", "出错：" + m["msg"])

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
        r.geometry("%dx%d+60+60" % (int(560 * s), int(520 * s))); r.configure(bg="#f7f9fc")
        self.listening = True
        self.save = tk.BooleanVar(value=True)
        bar = tk.Frame(r, bg="#f7f9fc"); bar.pack(fill="x", padx=8, pady=6)
        self.btn = tk.Button(bar, text="⏸ 暂停聆听", command=self.toggle, width=10); self.btn.pack(side="left")
        tk.Button(bar, text="■ 别说了", command=lambda: self.core.interrupt("已停"), width=8).pack(side="left", padx=4)
        tk.Checkbutton(bar, text="保存文字记录", variable=self.save, bg="#f7f9fc").pack(side="left", padx=6)
        self.big = tk.Label(r, text="直接说话就行，比如“今天有什么要我拍板的？”", font=("Microsoft YaHei", 15, "bold"),
                            fg="#1a2b4c", bg="#eaf1fb", justify="left", anchor="nw", wraplength=int(520 * s), padx=10, pady=8)
        self.big.pack(fill="x", padx=8)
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
                elif k == "reply_done": self.line("bot", p)
                elif k == "interrupt" and p: self.big.config(text="（" + p + "）")
                elif k == "latency": self.lat = "上一句：你说完→我开口 %.1f 秒" % p; self.status.config(text=self.lat)
        except queue.Empty:
            pass
        self.root.after(40, self.poll)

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
    if "--file" in sys.argv:
        filetest(sys.argv[sys.argv.index("--file") + 1])
    else:
        try:
            import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        app = App()
        if DRY:
            def done():
                logf("voicemate dry", "OK 界面已建好，大脑" + ("在线" if app.core.link.connected.is_set() else "未连上"), "状态:", app.status.cget("text")[:60])
                app.quit()
            app.root.after(20000, done)
        app.root.mainloop()
