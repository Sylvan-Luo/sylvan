# -*- coding: utf-8 -*-
"""callcue 笔记本端：采对方声音（系统播放 loopback）和自己（麦克风），识别后交给 mini 上的大脑出台词，
置顶小窗大字显示。用 pythonw 运行：pythonw callcue.py   （--selftest 只测采音和连接，不开窗口）

识别引擎（可替换）：
  mini    —— 说完一句把音频发到 mini，mini 上 whisper-large-v3-turbo 识别（免费，默认）
  aliyun  —— 阿里云百炼 Paraformer 实时识别，笔记本直连（要老板的 API Key，存在 Windows 凭据管理器 callcue-dashscope）
"""
import base64, ctypes, json, os, queue, re, socket, subprocess, sys, threading, time, uuid
from ctypes import wintypes

APP = os.path.join(os.environ.get("LOCALAPPDATA", "."), "callcue")
os.makedirs(APP, exist_ok=True)
CONF_PATH = os.path.join(APP, "config.json")
DEFAULT_CONF = {
    "ssh": r"C:\Windows\System32\OpenSSH\ssh.exe",
    "ssh_config": "",            # 本机的 ssh 配置文件和主机别名写在 %LOCALAPPDATA%\callcue\config.json
    "hosts": [],
    "remote_sock": "/Users/<you>/.callcue/brain.sock",
    "remote_cmd": "~/tools/callcue/brain.sh",
    "local_port": 47391,
    "asr": "auto",               # auto（凭据里有 Key 就用阿里云，否则 mini）| mini | aliyun
    "silence": 0.8,              # 停顿多久算一句说完（秒）
    "font": 22,
}
def load_conf():
    c = dict(DEFAULT_CONF)
    try:
        c.update(json.load(open(CONF_PATH, encoding="utf-8")))
    except Exception:
        pass
    return c
CONF = load_conf()

def logf(*a):
    try:
        with open(os.path.join(APP, "callcue.log"), "a", encoding="utf-8") as f:
            print(time.strftime("%m-%d %H:%M:%S"), *a, file=f)
    except Exception:
        pass

# ---------------- Windows 凭据管理器（只读，Key 不落文件） ----------------
class CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]
def read_cred(target):
    p = ctypes.POINTER(CREDENTIAL)()
    if not ctypes.windll.advapi32.CredReadW(target, 1, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        raw = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
        try:
            return raw.decode("utf-16-le").strip()
        except Exception:
            return raw.decode("utf-8", "ignore").strip()
    finally:
        ctypes.windll.advapi32.CredFree(p)

# ---------------- 采音 + 断句 ----------------
SR = 16000
FRAME = 480          # 30ms

class VAD:
    """能量断句：说话开始/结束，结束时回调整段 int16 PCM。"""
    def __init__(self, who, on_seg, on_voice=None, silence=0.8, floor=0.003, on_part=None):
        self.on_part, self.sent = on_part, 0          # on_part(who, pcm) 说话过程中每 0.5 秒先发一块，减少说完后的传输时间
        self.who, self.on_seg, self.on_voice = who, on_seg, on_voice
        self.silence, self.floor = silence, floor
        self.noise = floor
        self.buf, self.pre = [], []
        self.speaking, self.quiet, self.loud = False, 0, 0
        self.last_voice = 0.0
        self.blocked = lambda: False

    def feed(self, frame):          # float32 mono, FRAME 个样本
        import numpy as np
        rms = float(np.sqrt(np.mean(frame * frame)) + 1e-9)
        if self.blocked():
            rms = 0.0
        if not self.speaking:
            self.noise = 0.995 * self.noise + 0.005 * min(rms, self.noise * 3) if rms > 0 else self.noise
        thr = max(self.floor, self.noise * 3.0)
        voiced = rms > (thr * 0.6 if self.speaking else thr)
        if voiced:
            self.last_voice = time.time()
            if self.on_voice: self.on_voice(self.who)
        if not self.speaking:
            self.pre.append(frame); self.pre = self.pre[-10:]           # 300ms 预留
            self.loud = self.loud + 1 if voiced else 0
            if self.loud >= 3:
                self.speaking, self.buf, self.quiet, self.sent = True, list(self.pre), 0, 0
        else:
            self.buf.append(frame)
            self.quiet = 0 if voiced else self.quiet + 1
            n = len(self.buf)
            if self.on_part and n - self.sent >= 16 and self.quiet < 4:
                self.on_part(self.who, self._pcm(self.buf[self.sent:n])); self.sent = n
            if self.quiet * FRAME / SR >= self.silence or n * FRAME / SR >= 15:
                self._emit()

    @staticmethod
    def _pcm(frames):
        import numpy as np
        a = np.concatenate(frames) if frames else np.zeros(0, np.float32)
        return (np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()

    def _emit(self):
        keep = self.buf[:len(self.buf) - max(0, self.quiet - 8)]      # 去掉大部分尾部静音
        sent = self.sent
        self.speaking, self.buf, self.loud, self.pre, self.sent = False, [], 0, [], 0
        if len(keep) * FRAME / SR >= 0.35:
            self.on_seg(self.who, self._pcm(keep[sent:]) if self.on_part else self._pcm(keep), self.last_voice)
        elif self.on_part and sent:
            self.on_seg(self.who, b"", 0)          # 太短：让大脑丢掉已收的块

def capture(kind, sink, stop):
    """kind=other（系统播放 loopback）/ me（默认麦克风）；每 30ms 调 sink(frame)。"""
    import numpy as np, soundcard as sc          # 主线程已先 import（soundcard 在 import 时初始化 COM）
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    while not stop.is_set():
        try:
            if kind == "other":
                dev = sc.get_microphone(id=str(sc.default_speaker().name), include_loopback=True)
            else:
                dev = sc.default_microphone()
            sink(None, dev.name)
            with dev.recorder(samplerate=SR, blocksize=FRAME) as r:
                last_check = time.time()
                while not stop.is_set():
                    d = r.record(numframes=FRAME)
                    m = d.mean(axis=1) if d.ndim == 2 else d
                    sink(m.astype(np.float32), None)
                    if time.time() - last_check > 5:            # 换了耳机/默认设备就重开
                        last_check = time.time()
                        cur = sc.default_speaker().name if kind == "other" else sc.default_microphone().name
                        if kind == "other" and cur != dev.name or kind == "me" and cur != dev.name:
                            break
        except Exception as e:
            logf("capture", kind, repr(e)); sink(None, "采音出错：" + str(e)[:60]); time.sleep(2)

# ---------------- 阿里云 Paraformer 实时识别（对方声道） ----------------
class AliyunASR:
    URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
    def __init__(self, key, on_partial, on_final, on_status):
        self.key, self.on_partial, self.on_final, self.on_status = key, on_partial, on_final, on_status
        self.q = queue.Queue(maxsize=500)
        self.ok = False                  # 云识别在线时对方声道交给它；断了自动退回 mini 识别
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self, frame):
        import numpy as np
        try:
            self.q.put_nowait((np.clip(frame, -1, 1) * 32767).astype(np.int16).tobytes())
        except queue.Full:
            pass

    def _run(self):
        import websocket
        while not self.stop.is_set():
            ws = None
            try:
                ws = websocket.create_connection(self.URL, header=["Authorization: bearer " + self.key], timeout=10)
                tid = uuid.uuid4().hex
                ws.send(json.dumps({"header": {"action": "run-task", "task_id": tid, "streaming": "duplex"},
                                    "payload": {"task_group": "audio", "task": "asr", "function": "recognition",
                                                "model": "paraformer-realtime-v2",
                                                "parameters": {"format": "pcm", "sample_rate": SR,
                                                               "language_hints": ["zh", "en"],
                                                               "max_sentence_silence": int(CONF["silence"] * 1000)},
                                                "input": {}}}))
                ev = json.loads(ws.recv())
                if ev["header"].get("event") != "task-started":
                    raise RuntimeError(str(ev["header"])[:200])
                self.ok = True; self.on_status("阿里云识别已连接")
                ws.settimeout(0.01)
                with self.q.mutex: self.q.queue.clear()
                while not self.stop.is_set():
                    chunk = b""
                    try:
                        chunk = self.q.get(timeout=0.1)
                        while self.q.qsize() and len(chunk) < 6400:
                            chunk += self.q.get_nowait()
                    except queue.Empty:
                        pass
                    if chunk:
                        ws.send_binary(chunk)
                    while True:
                        try:
                            msg = ws.recv()
                        except websocket.WebSocketTimeoutException:
                            break
                        ev = json.loads(msg)
                        e = ev["header"].get("event")
                        if e == "result-generated":
                            s = ev["payload"]["output"].get("sentence", {})
                            if s.get("heartbeat"): continue
                            if s.get("sentence_end"): self.on_final(s.get("text", ""))
                            else: self.on_partial(s.get("text", ""))
                        elif e in ("task-failed", "task-finished"):
                            raise RuntimeError(str(ev["header"].get("error_message") or e)[:200])
            except Exception as ex:
                self.ok = False
                logf("aliyun", repr(ex)); self.on_status("阿里云识别连不上（暂用 mini 识别）：" + str(ex)[:60])
                time.sleep(2)
            finally:
                try: ws and ws.close()
                except Exception: pass

# ---------------- 连 mini 大脑 ----------------
class BrainLink:
    def __init__(self, on_msg, on_status):
        self.on_msg, self.on_status = on_msg, on_status
        self.sock, self.ssh = None, None
        self.wlock = threading.Lock()
        self.connected = threading.Event()
        self.closing = False
        self.after_connect = None
        threading.Thread(target=self._loop, daemon=True).start()

    def _try_connect(self):
        s = socket.create_connection(("127.0.0.1", CONF["local_port"]), timeout=5)
        f = s.makefile("rb")
        s.sendall(b'{"t":"hello"}\n')
        line = f.readline()
        if not line:
            s.close(); raise OSError("no hello")
        s.settimeout(None)
        return s, f, json.loads(line)

    def _start_ssh(self, host):
        if self.ssh and self.ssh.poll() is None:
            self.ssh.kill()
        args = [CONF["ssh"]] + (["-F", CONF["ssh_config"]] if CONF["ssh_config"] else []) + ["-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                "-L", "127.0.0.1:%d:%s" % (CONF["local_port"], CONF["remote_sock"]), host, CONF["remote_cmd"]]
        self.ssh = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=0x08000000)
        t0 = time.time()
        line = b""
        while time.time() - t0 < 25:
            line = self.ssh.stdout.readline()
            if not line or b"brain" in line:
                break
        logf("ssh", host, line[:200])
        return b"ready" in line

    def _loop(self):
        n = 0
        while not self.closing:
            try:
                try:
                    s, f, hello = self._try_connect()          # 已有转发（上次没关）就直接用
                except OSError:
                    if not CONF["hosts"]:
                        self.on_status("没配置 ssh 主机：在 %LOCALAPPDATA%\\callcue\\config.json 里写 hosts / ssh_config"); time.sleep(30); continue
                    host = CONF["hosts"][n % len(CONF["hosts"])]
                    self.on_status("正在连 mini 大脑（%s）…" % host)
                    if not self._start_ssh(host):
                        raise OSError("ssh/大脑没起来")
                    for _ in range(20):
                        try:
                            s, f, hello = self._try_connect(); break
                        except OSError:
                            time.sleep(0.3)
                    else:
                        raise OSError("转发连不上")
                self.sock = s; n = 0
                self.on_status("大脑在线（%s，识别：%s）" % (hello.get("model"), "阿里云" if read_cred("callcue-dashscope") and CONF["asr"] != "mini" else "mini 本地"))
                self.connected.set()
                if self.after_connect: self.after_connect()
                for line in f:
                    try: self.on_msg(json.loads(line))
                    except Exception as e: logf("msg", repr(e))
                raise OSError("连接断开")
            except Exception as e:
                self.connected.clear(); self.sock = None; n += 1
                if not self.closing:
                    logf("link", repr(e)); self.on_status("大脑断开：%s，3 秒后重连" % str(e)[:40])
                    time.sleep(3)

    def send(self, obj):
        s = self.sock
        if not s: return False
        try:
            with self.wlock:
                s.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            return True
        except OSError:
            return False

    def close(self):
        self.closing = True
        try: self.sock and self.sock.close()
        except Exception: pass
        if self.ssh and self.ssh.poll() is None:
            self.ssh.kill()

# ---------------- 全局快捷键 ----------------
def hotkeys(callbacks):
    """Ctrl+Alt+P 暂停/继续，Ctrl+Alt+N 换个说法，Ctrl+Alt+C 清空。"""
    u = ctypes.windll.user32
    keys = {1: ord("P"), 2: ord("N"), 3: ord("C")}
    ok = [i for i, vk in keys.items() if u.RegisterHotKey(None, i, 0x0001 | 0x0002 | 0x4000, vk)]
    msg = wintypes.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x0312 and msg.wParam in callbacks:
            callbacks[msg.wParam]()

# ---------------- 模拟面试：语音播报（Windows 自带 Huihui）与点评页 ----------------
TTS_PS = r"""Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'zh-CN' } | Select-Object -First 1
if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }
$s.Rate = 1
if ($env:CALLCUE_TTS_VOL) { $s.Volume = [int]$env:CALLCUE_TTS_VOL }
while ($null -ne ($l = [Console]::In.ReadLine())) {
  if ($l -eq 'STOP') { continue }
  $t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($l)); $s.Speak($t)
  [Console]::Out.WriteLine('done'); [Console]::Out.Flush() }"""

class Speaker:
    """一句一句念；busy 期间（以及念完 0.6 秒内）麦克风不收音，免得把面试官的声音当成回答。"""
    def __init__(self):
        self.q, self.proc, self.pending, self.last_end = queue.Queue(), None, 0, 0.0
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def busy(self):
        return self.pending > 0 or time.time() - self.last_end < 0.6

    def say(self, text):
        text = text.strip()
        if text:
            self.pending += 1; self.q.put(text)

    def _run(self):
        while True:
            text = self.q.get()
            try:
                if not self.proc or self.proc.poll() is not None:
                    ps1 = os.path.join(APP, "tts.ps1")
                    with open(ps1, "w", encoding="utf-8-sig") as fh: fh.write(TTS_PS)
                    self.proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1],
                                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=0x08000000)
                self.proc.stdin.write((base64.b64encode(text.encode("utf-8")).decode() + "\r\n").encode()); self.proc.stdin.flush()
                while True:
                    line = self.proc.stdout.readline()
                    if not line or b"done" in line: break
            except Exception as e:
                logf("tts", repr(e)); self.proc = None
            finally:
                self.pending -= 1; self.last_end = time.time()

    def close(self):
        try: self.proc and self.proc.kill()
        except Exception: pass

def md_to_html(md, title):
    import html as H
    out, table = [], False
    def inline(x):
        x = H.escape(x)
        return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", x)
    for line in md.splitlines():
        l = line.strip()
        if l.startswith("|"):
            cells = [c.strip() for c in l.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c): continue
            if not table: out.append("<table>"); table = True; tag = "th"
            else: tag = "td"
            out.append("<tr>" + "".join("<%s>%s</%s>" % (tag, inline(c), tag) for c in cells) + "</tr>"); continue
        if table: out.append("</table>"); table = False
        m = re.match(r"(#{1,3})\s+(.*)", l)
        if m: out.append("<h%d>%s</h%d>" % (len(m.group(1)), inline(m.group(2)), len(m.group(1))))
        elif l.startswith(">"): out.append("<p class=note>" + inline(l.lstrip("> ")) + "</p>")
        elif re.match(r"(\d+\.|[-*])\s+", l): out.append("<p class=li>" + inline(l) + "</p>")
        elif l: out.append("<p>" + inline(l) + "</p>")
    if table: out.append("</table>")
    css = ("body{font-family:'Microsoft YaHei',sans-serif;max-width:860px;margin:24px auto;line-height:1.6;color:#222}"
           "h1{color:#1f4e9c}h2{border-left:4px solid #1f4e9c;padding-left:8px;margin-top:22px}"
           "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px;vertical-align:top}th{background:#eef3fb}"
           ".li{margin:2px 0 2px 12px}.note{background:#f3f6fb;border-left:4px solid #9bb3d9;padding:6px 10px;color:#444}@media print{body{margin:0}}")
    return "<!doctype html><meta charset=utf-8><title>%s</title><style>%s</style>%s" % (H.escape(title), css, "\n".join(out))

# ---------------- 窗口 ----------------
class App:
    def __init__(self):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.events = tk, queue.Queue()
        self.root = root = tk.Tk()
        root.title("通话提词器 callcue")
        root.attributes("-topmost", True)
        sc_ = root.winfo_fpixels("1i") / 96.0                 # 高分屏缩放
        root.geometry("%dx%d+40+40" % (int(820 * sc_), int(560 * sc_)))
        root.configure(bg="#fffdf3")
        self.mode = tk.StringVar(value="面试")
        self.save = tk.BooleanVar(value=False)
        self.running = False
        self.paused = False
        self.seg = 0
        self.speech_end = {}           # seg -> 对方说完的时间
        self.pending_end = None        # 触发当前台词的“对方说完”时间
        self.cue_text, self.cue_t0 = "", None
        self.lat = ""
        self.background = self._load_bg()
        self.record_file = None

        bar = tk.Frame(root, bg="#fffdf3"); bar.pack(fill="x", padx=8, pady=(6, 2))
        ttk.Combobox(bar, textvariable=self.mode, values=["面试", "客户沟通", "模拟面试官"], width=10, state="readonly").pack(side="left")
        self.jd = tk.StringVar(value="量化研究实习")
        self.jd_box = ttk.Combobox(bar, textvariable=self.jd, values=["量化研究实习", "自定义（用通话背景里的 JD）"], width=14, state="readonly")
        self.jd_box.pack(side="left", padx=2)
        tk.Button(bar, text="通话背景…", command=self.edit_bg).pack(side="left", padx=4)
        self.btn_go = tk.Button(bar, text="▶ 开始", width=8, command=self.toggle, bg="#d9f2d9"); self.btn_go.pack(side="left", padx=4)
        self.btn_pause = tk.Button(bar, text="暂停", command=self.pause); self.btn_pause.pack(side="left", padx=2)
        tk.Button(bar, text="换个说法/我答完了", command=self.again).pack(side="left", padx=2)
        tk.Button(bar, text="结束并出点评", command=self.report).pack(side="left", padx=2)
        tk.Button(bar, text="清空", command=self.clear).pack(side="left", padx=2)
        tk.Checkbutton(bar, text="保存文字记录", variable=self.save, bg="#fffdf3").pack(side="left", padx=6)

        self.cue = tk.Label(root, text="点「▶ 开始」，对方说完一句，这里出现你可以照念的话。", font=("Microsoft YaHei", CONF["font"], "bold"),
                            fg="#1a1a1a", bg="#fff6c8", justify="left", anchor="nw", wraplength=730, padx=10, pady=8)
        self.cue.pack(fill="x", padx=8, pady=4)
        self.prev = tk.Label(root, text="", font=("Microsoft YaHei", 12), fg="#888", bg="#fffdf3", justify="left",
                             anchor="nw", wraplength=730)
        self.prev.pack(fill="x", padx=12)
        foot = tk.Frame(root, bg="#fffdf3"); foot.pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        tk.Label(foot, text="⚠ 视频通话共享屏幕时，对方会看到这个窗口。", fg="#c0392b", bg="#fffdf3",
                 font=("Microsoft YaHei", 10, "bold")).pack(side="top", anchor="w")
        tk.Label(foot, text="快捷键（任何窗口里都能用）：Ctrl+Alt+P 暂停/继续　Ctrl+Alt+N 换个说法　Ctrl+Alt+C 清空", fg="#555",
                 bg="#fffdf3", font=("Microsoft YaHei", 9)).pack(side="top", anchor="w")
        self.status = tk.Label(foot, text="", fg="#555", bg="#fffdf3", font=("Microsoft YaHei", 9), anchor="w")
        self.status.pack(side="top", fill="x")
        self.txt = tk.Text(root, height=8, font=("Microsoft YaHei", 11), wrap="word", bg="#ffffff", relief="flat")
        self.txt.pack(fill="both", expand=True, padx=8, pady=4)
        self.txt.tag_config("other", foreground="#1f4e9c"); self.txt.tag_config("me", foreground="#777")
        self.txt.tag_config("partial", foreground="#aab")
        root.bind("<Configure>", lambda e: (self.cue.config(wraplength=max(200, root.winfo_width() - 40)),
                                            self.prev.config(wraplength=max(200, root.winfo_width() - 40))))
        root.protocol("WM_DELETE_WINDOW", self.quit)

        self.link = BrainLink(lambda m: self.events.put(("brain", m)), lambda s: self.events.put(("status", s)))
        self.link.after_connect = lambda: (self.link.send({"t": "jds"}), self._send_start())
        self.speaker = None
        self.mock = False
        self.report_md, self.speak_buf = None, ""
        threading.Thread(target=hotkeys, args=({1: lambda: self.events.put(("ui", "pause")),
                                                 2: lambda: self.events.put(("ui", "again")),
                                                 3: lambda: self.events.put(("ui", "clear"))},), daemon=True).start()
        self.stop_cap = threading.Event()
        self.cloud = None
        root.after(40, self.poll)

    # ----- 背景 -----
    def _load_bg(self):
        try: return open(os.path.join(APP, "background.txt"), encoding="utf-8").read()
        except Exception: return ""

    def edit_bg(self):
        tk = self.tk
        w = tk.Toplevel(self.root); w.title("这通电话的背景"); w.attributes("-topmost", True); w.geometry("620x380")
        tk.Label(w, text="对方是谁（公司/职位/怎么认识的）、这通电话的目的、底线、我想问的问题。\n面试：岗位名、公司做什么。客户：对方要做什么、我们用什么身份。",
                 justify="left").pack(anchor="w", padx=8, pady=4)
        t = tk.Text(w, font=("Microsoft YaHei", 11), wrap="word"); t.pack(fill="both", expand=True, padx=8)
        t.insert("1.0", self.background)
        def ok():
            self.background = t.get("1.0", "end").strip()
            open(os.path.join(APP, "background.txt"), "w", encoding="utf-8").write(self.background)
            if self.running: self._send_start()
            w.destroy()
        tk.Button(w, text="保存（通话中改了会立即生效）", command=ok).pack(pady=6)

    # ----- 开始/结束 -----
    def toggle(self):
        if self.running: self.stop()
        else: self.start()

    def _send_start(self):
        if self.running:
            mode = {"面试": "interview", "客户沟通": "client", "模拟面试官": "mock"}[self.mode.get()]
            bg = self.background
            if mode == "mock" and not self.jd.get().startswith("自定义"): bg = self.jd.get()
            self.link.send({"t": "start", "mode": mode, "background": bg})

    def start(self):
        import numpy as np
        self.running, self.paused = True, False
        self.btn_go.config(text="■ 结束", bg="#f6d5d5")
        self.stop_cap = threading.Event()
        if self.save.get():
            d = os.path.join(os.path.expanduser("~"), "Documents", "callcue记录"); os.makedirs(d, exist_ok=True)
            self.record_file = os.path.join(d, time.strftime("%Y%m%d-%H%M") + "-" + self.mode.get() + ".txt")
        else:
            self.record_file = None
        self.mock = self.mode.get() == "模拟面试官"
        self.mock_t0, self.answer_segs, self.report_md = time.time(), 0, None
        if self.mock and not self.speaker: self.speaker = Speaker()
        self._send_start()
        self.vad_other = VAD("other", self._on_seg, silence=CONF["silence"], floor=0.002, on_part=self._on_part)
        self.vad_me = VAD("me", self._on_seg, silence=CONF["silence"], floor=0.004, on_part=self._on_part)
        self.vad_me.blocked = lambda: time.time() - self.vad_other.last_voice < 0.3   # 对方在说时不收麦克风（防回声）
        if self.mock:                                   # 模拟面试：面试官在念时不收麦克风；回答可以有停顿
            self.vad_me.blocked = lambda: self.speaker.busy
            self.vad_me.silence = 1.2
        if CONF["asr"] in ("auto", "aliyun") and not self.mock:
            key = read_cred("callcue-dashscope")
            if not key:
                if CONF["asr"] == "aliyun": self.set_status("凭据管理器里没有 callcue-dashscope，用 mini 识别")
            else:
                self.cloud = AliyunASR(key, lambda t: self.events.put(("partial", t)),
                                       lambda t: self.events.put(("final", t)), lambda s: self.events.put(("status", s)))
            key = None
        for kind, vad in ((("me", self.vad_me),) if self.mock else (("other", self.vad_other), ("me", self.vad_me))):
            def sink(frame, info, vad=vad, kind=kind):
                if info is not None:
                    self.events.put(("status", ("对方声音来自：" if kind == "other" else "麦克风：") + info)); return
                if self.paused: return
                vad.feed(frame)
                if kind == "other" and self.cloud: self.cloud.feed(frame)
            threading.Thread(target=capture, args=(kind, sink, self.stop_cap), daemon=True).start()

    def stop(self):
        self.running = False
        self.btn_go.config(text="▶ 开始", bg="#d9f2d9")
        self.stop_cap.set()
        if self.cloud: self.cloud.stop.set(); self.cloud = None
        self.link.send({"t": "stop"})
        self.set_status("已结束" + ("，记录在 " + self.record_file if self.record_file else ""))

    def _on_part(self, who, pcm):
        if who == "other" and self.cloud and self.cloud.ok: return
        self.link.send({"t": "audio", "who": who, "seg": "%s%d" % (who, self.seg + 1), "part": True, "pcm": base64.b64encode(pcm).decode()})

    def _on_seg(self, who, pcm, end_t):
        if who == "other" and self.cloud and self.cloud.ok:
            return                                   # 对方声道由云识别处理
        self.seg += 1; sid = "%s%d" % (who, self.seg)
        if self.mock and who == "me" and end_t: self.answer_segs += 1
        if who == "other": self.speech_end[sid] = end_t
        self.link.send({"t": "audio", "who": who, "seg": sid, "drop": not end_t, "pcm": base64.b64encode(pcm).decode()})

    def pause(self):
        self.paused = not self.paused
        self.btn_pause.config(text="继续" if self.paused else "暂停", bg="#ffd27f" if self.paused else "SystemButtonFace")
        self.link.send({"t": "pause", "on": self.paused})
        self.set_status("已暂停（不听、不出台词）" if self.paused else "继续")

    def again(self):
        self.pending_end = None
        if self.mock:                                   # 模拟面试里这个键 = 我答完了
            self.answer_segs = 0; self.link.send({"t": "turn"}); return
        self.link.send({"t": "again"})

    def report(self):
        if self.running and self.mock:
            self.answer_segs = 0; self.link.send({"t": "report", "minutes": round((time.time() - self.mock_t0) / 60, 1)}); self.set_status("正在生成点评…")

    def clear(self):
        self.txt.delete("1.0", "end"); self.prev.config(text=""); self.cue.config(text="")

    def set_status(self, s):
        self.status.config(text=(s + ("   " + self.lat if self.lat else ""))[:110])

    def add_line(self, who, text):
        self.txt.delete("partial.first", "partial.last") if self.txt.tag_ranges("partial") else None
        self.txt.insert("end", (("面试官：" if self.mock else "对方：") if who == "other" else "我：") + text + "\n", who)
        self.txt.see("end")
        if self.record_file:
            with open(self.record_file, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + ("对方：" if who == "other" else "我：") + text + "\n")

    # ----- 事件 -----
    def poll(self):
        try:
            while True:
                kind, m = self.events.get_nowait()
                if kind == "status": self.set_status(m)
                elif kind == "ui": getattr(self, m)()
                elif kind == "partial":
                    if self.txt.tag_ranges("partial"): self.txt.delete("partial.first", "partial.last")
                    self.txt.insert("end", "对方：" + m + "\n", "partial"); self.txt.see("end")
                elif kind == "final" and m.strip():
                    self.add_line("other", m)
                    self.pending_end = self.vad_other.last_voice if self.running else None
                    self.link.send({"t": "text", "who": "other", "text": m})
                elif kind == "brain": self.on_brain(m)
        except queue.Empty:
            pass
        if self.running and self.mock and self.answer_segs and not self.speaker.busy \
                and not self.vad_me.speaking and time.time() - self.vad_me.last_voice > CONF.get("answer_silence", 2.5):
            self.answer_segs = 0
            if time.time() - self.mock_t0 > CONF.get("mock_minutes", 10) * 60: self.report()
            else: self.link.send({"t": "turn"})
        if self.running and self.mock:
            el = int(time.time() - self.mock_t0)
            self.root.title("通话提词器 · 模拟面试 %d:%02d" % (el // 60, el % 60))
        self.root.after(40, self.poll)

    def on_brain(self, m):
        t = m.get("t")
        if t == "text" and m.get("text"):
            self.add_line(m["who"], m["text"])
            if m["who"] == "other": self.pending_end = self.speech_end.pop(m.get("seg"), None)
        elif t == "jds":
            self.jd_box.config(values=m["list"] + ["自定义（用通话背景里的 JD）"])
        elif t == "cue_start" and m.get("kind") == "report":
            self.report_md = ""; self.cue.config(text="正在写点评报告…")
        elif t == "cue_delta" and self.report_md is not None:
            self.report_md += m["d"]
        elif t == "cue_end" and self.report_md is not None:
            self.save_report(self.report_md); self.report_md = None
        elif t == "cue_start":
            self.speak_buf = ""
            if self.cue_text: self.prev.config(text="上一句：" + self.cue_text)
            self.cue_text, self.cue_t0, self.first_lat = "", time.time(), None
            self.cue.config(text="…")
        elif t == "cue_delta":
            if self.first_lat is None and self.pending_end:
                self.first_lat = time.time() - self.pending_end
            self.cue_text += m["d"]; self.cue.config(text=self.cue_text)
            if self.mock:                               # 一句一句交给语音，边生成边念
                self.speak_buf += m["d"]
                while True:
                    mm = re.search(r"[。！？!?；]", self.speak_buf)
                    if not mm: break
                    self.speaker.say(self.speak_buf[:mm.end()]); self.speak_buf = self.speak_buf[mm.end():]
        elif t == "cue_end":
            if self.mock:
                self.speaker.say(self.speak_buf); self.speak_buf = ""
                self.add_line("other", self.cue_text)
            if self.pending_end:
                self.lat = "说完→首字 %.1fs，→整句 %.1fs" % (self.first_lat or 0, time.time() - self.pending_end)
                logf("latency", self.lat, "brain first_ms", m.get("first_ms"))
                self.pending_end = None
            self.set_status(self.status.cget("text").split("   ")[0])
            if self.record_file and self.cue_text:
                with open(self.record_file, "a", encoding="utf-8") as f:
                    f.write(time.strftime("%H:%M:%S ") + "【台词】" + self.cue_text + "\n")
        elif t == "status": self.set_status(m["msg"])
        elif t == "err": self.set_status("出错：" + m["msg"])

    def save_report(self, md):
        d = os.path.join(os.path.expanduser("~"), "Documents", "callcue记录"); os.makedirs(d, exist_ok=True)
        f = os.path.join(d, "模拟面试点评-" + time.strftime("%Y%m%d-%H%M") + ".html")
        with open(f, "w", encoding="utf-8") as fh: fh.write(md_to_html(md, "模拟面试点评"))
        logf("report saved", f, len(md), "chars")
        self.cue.config(text="点评已生成，已在浏览器打开：\n" + f)
        self.set_status("点评：" + f)
        if not os.environ.get("CALLCUE_DEMO"):
            try: os.startfile(f)
            except Exception: pass
        self.stop()
        if os.environ.get("CALLCUE_DEMO"): self.root.after(2000, self.quit)    # 演示：出完点评自动关窗

    def quit(self):
        try:
            self.stop_cap.set(); self.link.send({"t": "stop"}); self.link.close()
            if self.speaker: self.speaker.close()
        finally:
            self.root.destroy()

def filetest(path, speak=False):
    """回放测试：把 wav（16k 单声道）按实时节奏喂给断句器→大脑，打印识别、台词和延迟。speak=True 时同时用扬声器播放，并改从 loopback 采。"""
    import numpy as np, wave
    w = wave.open(path); a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    ev = queue.Queue(); ends = {}; segn = [0]
    link = BrainLink(lambda m: ev.put(m), lambda s: print("status:", s))
    link.connected.wait(60)
    link.send({"t": "start", "mode": "interview", "background": "远程量化研究实习的一面，对方是研究负责人。"})
    time.sleep(3)
    def on_part(who, pcm):
        link.send({"t": "audio", "who": who, "seg": segn[0] + 1, "part": True, "pcm": base64.b64encode(pcm).decode()})
    def on_seg(who, pcm, end_t):
        segn[0] += 1; ends[segn[0]] = end_t
        link.send({"t": "audio", "who": who, "seg": segn[0], "drop": not end_t, "pcm": base64.b64encode(pcm).decode()})
    vad = VAD("other", on_seg, silence=CONF["silence"], floor=0.002, on_part=on_part)
    cloud = None
    if "--cloud" in sys.argv:
        k = read_cred("callcue-dashscope")
        def fin(t):
            if t.strip():
                segn[0] += 1; ends[segn[0]] = vad.last_voice
                ev.put({"t": "text", "seg": segn[0], "asr_ms": 0, "text": "(云)" + t})
                link.send({"t": "text", "who": "other", "text": t})
        cloud = AliyunASR(k, lambda t: None, fin, lambda s: print("status:", s)); k = None
        vad.on_seg = lambda *x: None; vad.on_part = None
        while not cloud.ok: time.sleep(0.1)
    t0 = time.time()
    def feeder():
        for i in range(0, len(a) - FRAME, FRAME):
            while time.time() < t0 + i / SR: time.sleep(0.005)
            vad.feed(a[i:i + FRAME])
            if cloud: cloud.feed(a[i:i + FRAME])
        for _ in range(60):
            vad.feed(np.zeros(FRAME, np.float32))
            if cloud: cloud.feed(np.zeros(FRAME, np.float32))
            time.sleep(0.03)
    threading.Thread(target=feeder, daemon=True).start()
    end = None; cue = ""; first = None; stats = []
    deadline = t0 + len(a) / SR + 20
    while time.time() < deadline:
        try: m = ev.get(timeout=0.5)
        except queue.Empty: continue
        if m["t"] == "text":
            end = ends.get(m["seg"]); print("[%.1fs] 对方(识别 %dms)：%s" % (time.time() - t0, m["asr_ms"], m["text"]))
            print("     说完→识别完 %.2fs" % (time.time() - end))
        elif m["t"] == "cue_start": cue, first = "", None
        elif m["t"] == "cue_delta":
            if first is None: first = time.time() - end
            cue += m["d"]
        elif m["t"] == "cue_end":
            tot = time.time() - end; stats.append((first, tot))
            print("     台词：%s\n     说完→首字 %.2fs，→整句 %.2fs" % (cue, first, tot))
    if stats:
        print("平均 首字 %.2fs 整句 %.2fs（%d 句）" % (sum(x[0] for x in stats) / len(stats), sum(x[1] for x in stats) / len(stats), len(stats)))
    link.close()

def selftest():
    """不开窗口：采 6 秒两路声音的音量，连一次大脑。"""
    import numpy as np
    lv = {"other": [], "me": []}; names = {}
    stop = threading.Event()
    for k in lv:
        def sink(fr, info, k=k):
            if info is not None: names[k] = info
            else: lv[k].append(float(np.sqrt(np.mean(fr * fr))))
        threading.Thread(target=capture, args=(k, sink, stop), daemon=True).start()
    st = []
    link = BrainLink(lambda m: st.append(m), lambda s: st.append(s))
    time.sleep(15); stop.set()
    for k, v in lv.items():
        print(k, names.get(k), "frames", len(v), "max rms %.4f" % (max(v) if v else 0))
    print("brain:", st[-3:])
    link.close()

if __name__ == "__main__":
    import numpy, soundcard        # noqa: 必须在主线程先 import，子线程里第一次 import 会因 COM 已初始化而报错
    import warnings; warnings.filterwarnings("ignore")
    if "--file" in sys.argv:
        filetest(sys.argv[sys.argv.index("--file") + 1])
    elif "--cloudtest" in sys.argv:      # 只测阿里云连通（没 Key 时用假 Key，应返回鉴权错误）
        k = read_cred("callcue-dashscope") or "sk-invalid"
        print("凭据里有 Key" if k != "sk-invalid" else "凭据里没有 Key，用假 Key 测连通")
        a = AliyunASR(k, print, lambda t: print("FINAL", t), print)
        time.sleep(6); a.stop.set()
    elif "--selftest" in sys.argv:
        selftest()
    else:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        app = App()
        if "--smoke" in sys.argv:        # 体检：起到主界面、等大脑在线就退出；不开始、不采音
            def smoke():
                t0 = time.time()
                while time.time() - t0 < 40 and not app.link.connected.is_set(): time.sleep(0.2)
                logf("smoke", "OK 主界面已起、大脑在线" if app.link.connected.is_set() else "FAIL 40 秒内没连上大脑")
                app.events.put(("ui", "quit"))
            threading.Thread(target=smoke, daemon=True).start()
        if "--demo-mock" in sys.argv:    # 测试：静音跑一场模拟面试（注入文字回答），最后出点评页
            os.environ["CALLCUE_TTS_VOL"] = "0"; os.environ["CALLCUE_DEMO"] = "1"
            app.mode.set("模拟面试官")
            def demo_mock():
                answers = ["可以，同意转写。",
                           "我的思路是先写出分布函数，再求导得到密度，最后算期望，具体数字我需要再算一下。",
                           "这个我不太确定，能给点提示吗？"]
                time.sleep(4)
                for a in answers:
                    t0 = time.time()
                    while time.time() - t0 < 60 and (app.speaker is None or app.speaker.busy or not app.cue_text): time.sleep(0.3)
                    time.sleep(1.5); app.cue_text = ""
                    app.events.put(("brain", {"t": "text", "who": "me", "text": a}))
                    app.link.send({"t": "text", "who": "me", "text": a}); app.link.send({"t": "turn"})
                    time.sleep(2)
                t0 = time.time()
                while time.time() - t0 < 60 and app.speaker.busy: time.sleep(0.3)
                app.events.put(("ui", "report"))
            app.root.after(1500, app.start)
            threading.Thread(target=demo_mock, daemon=True).start()
        if "--demo" in sys.argv:         # 测试用：自动开始，并小音量播放一段录音给 loopback 采
            wav = sys.argv[sys.argv.index("--demo") + 1]
            def demo():
                import numpy as np, wave, soundcard as sc
                ctypes.windll.ole32.CoInitializeEx(None, 0)
                w = wave.open(wav); a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
                time.sleep(6); sc.default_speaker().play(a * 0.08, samplerate=SR)
                time.sleep(15); app.events.put(("ui", "quit"))
            app.root.after(1500, app.start)
            threading.Thread(target=demo, daemon=True).start()
        app.root.mainloop()
