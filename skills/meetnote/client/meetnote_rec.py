# -*- coding: utf-8 -*-
"""meetnote 笔记本端：把会议里别人的声音（系统播放 loopback）和自己的麦克风分两路录成小段 wav，供 mini 拉走转写。
用法：pythonw meetnote_rec.py            开小窗，点“结束并整理”或关窗结束
      python  meetnote_rec.py --headless [--seconds N]   不开窗（测试/远程启动）
目录：%LOCALAPPDATA%\\meetnote\\sessions\\<开始时间>\\ out\\ch_序号_起始毫秒.wav（16k 单声道），status.json，done（结束标记），stop（放进来就结束）
不联网、不识别，只录音。"""
import sys, os, time, json, threading, wave, ctypes
try: import meetnote_vad       # 人声检测（同目录，Silero VAD）；缺了就不检测
except Exception: meetnote_vad = None
SR, BLK = 16000, 1600                      # 100 ms 一块
MIN_S, MAX_S = 45, 75                      # 每段 45–75 秒，过了 45 秒遇到安静处就切
FLOOR = {"sys": 1e-5, "mic": 1e-3}         # 低于这个峰值算没声音。会议声音那路跟着系统音量变小（静音时是 0），所以门槛很低、存盘前再放大
MAX_HOURS, IDLE_MIN = 5, 30                # 最长 5 小时；会议声音连续 30 分钟没动静自动结束
ROOT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "meetnote")
NAMES = {"sys": "会议声音", "mic": "我的麦克风"}

def logf(d, *a):
    try:
        with open(os.path.join(d, "rec.log"), "a", encoding="utf-8") as f: f.write(time.strftime("%H:%M:%S ") + " ".join(map(str, a)) + "\n")
    except Exception: pass

class Chan:
    def __init__(self, ch, d, base=0):
        self.ch, self.d, self.buf, self.t0, self.n, self.seq, self.alive = ch, d, [], None, 0, base, True
        self.level, self.last_sound, self.dev, self.err, self.saved, self.lock, self.ref = 0.0, 0.0, "", "", 0, threading.Lock(), 0.0
        self.meter, self.skipped = (meetnote_vad.SpeechMeter() if meetnote_vad else None), 0
    def speech(self, window):
        return self.meter.speech(window) if self.meter else None
    def feed(self, x, now):
        import numpy as np
        rms = float(np.sqrt((x * x).mean() + 1e-12)); self.level = rms
        if self.meter: self.meter.feed(x * min(300.0, max(1.0, 0.1 / max(self.ref, 1e-6))), now)   # 系统音量小也能检：按这一路的音量放大再检
        if float(np.abs(x).max()) > FLOOR[self.ch]: self.last_sound = now
        self.ref = max(self.ref * 0.9995, rms)
        with self.lock:
            if self.t0 is None: self.t0 = now - len(x) / SR
            self.buf.append(x); self.n += len(x)
            dur = self.n / SR
        if dur >= MAX_S or (dur >= MIN_S and rms < max(0.08 * self.ref, FLOOR[self.ch] / 3)): self.cut()
    def cut(self):
        import numpy as np
        with self.lock:
            buf, t0, self.buf, self.t0, self.n = self.buf, self.t0, [], None, 0
        if not buf: return
        a = np.concatenate(buf); pk = float(np.abs(a).max())
        if pk < FLOOR[self.ch] / (1 if self.ch == "sys" else 3): return        # 整段没声音，不存
        sp = self.speech(len(a) / SR + 1.5)        # 只记日志、照常存：人声检测会漏判时宁可多存
        if sp is not None and sp < 0.3: self.skipped += 1; logf(self.d, self.ch, self.dev, "段 %d 没听到人声（%.0f 秒，峰值 %.4f）" % (self.seq + 1, len(a) / SR, pk))
        gain = 0.3 / pk if (self.ch == "sys" and pk < 0.05) else 1.0           # 系统音量开得小时放大再存
        if gain != 1.0: logf(self.d, self.ch, "段", self.seq + 1, "放大", round(gain, 1))
        a = (np.clip(a * gain, -1, 1) * 32767).astype(np.int16)
        self.seq += 1; name = "%s_%04d_%d.wav" % (self.ch, self.seq, int(t0 * 1000))
        tmp = os.path.join(self.d, "tmp", name)
        with wave.open(tmp, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(a.tobytes())
        os.replace(tmp, os.path.join(self.d, "out", name)); self.saved += 1

class Group:
    """会议声音：每个播放设备各录一路；我的麦克风：每个录音设备各录一路。通话软件常用“通信设备”（比如蓝牙耳机的 Hands-Free
    扬声器和麦克风），不一定是默认设备；2026-12-30 只录默认设备，一场腾讯会议别人的声音和老板耳机麦克风里的话全没录到。
    多路同时录到同一句时，mini 转写（transcribe.py build）去重。"""
    def __init__(self, d, ch="sys"): self.d, self.m, self.t0, self.ch = d, {}, time.time(), ch
    skipped = property(lambda s: sum(c.skipped for c in s.m.values()))
    def speech(self, window):
        v = [c.speech(window) for c in s_alive(self)]
        v = [x for x in v if x is not None]
        return max(v) if v else None
    level = property(lambda s: max([c.level for c in s.m.values() if c.alive] or [0.0]))
    last_sound = property(lambda s: max([c.last_sound for c in s.m.values()] + [s.t0]), lambda s, v: setattr(s, "t0", v))
    saved = property(lambda s: sum(c.saved for c in s.m.values()))
    dev = property(lambda s: " + ".join(c.dev for c in s.m.values() if c.alive and c.dev))
    err = property(lambda s: "" if any(c.alive and not c.err for c in s.m.values()) else ([c.err for c in s.m.values() if c.err] or ["没找到播放设备" if s.ch == "sys" else "没找到录音设备"])[0])
    def cut(self):
        for c in list(self.m.values()): c.cut()

def s_alive(g): return [c for c in g.m.values() if c.alive]

def scan(g, stop):
    """每 5 秒看一遍有哪些播放（会议声音）/录音（我的麦克风）设备，新出现的（中途连上的耳机）就加录一路。"""
    import soundcard as sc
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    while not stop.is_set():
        try:
            for dv in sc.all_microphones(include_loopback=True):
                if bool(dv.isloopback) != (g.ch == "sys"): continue
                c = g.m.get(dv.id)
                if c is not None and c.alive: continue
                if c is None: c = g.m[dv.id] = Chan(g.ch, g.d, base=1000 * len(g.m)); c.last_sound = g.t0
                c.alive = True; threading.Thread(target=capture, args=(c, stop, dv.id), daemon=True).start()
        except Exception as e:
            logf(g.d, g.ch, "找设备出错", repr(e))
        stop.wait(5)

def capture(c, stop, dev_id=None):
    import numpy as np, soundcard as sc
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    while not stop.is_set():
        try:
            if dev_id is not None and dev_id not in [x.id for x in sc.all_microphones(include_loopback=True)]:
                logf(c.d, c.ch, "设备没了", c.dev); c.level = 0.0; c.alive = False; return
            dev = sc.get_microphone(id=dev_id, include_loopback=True) if dev_id is not None else sc.default_microphone()
            c.dev = dev.name; c.err = ""; logf(c.d, c.ch, "设备", dev.name)
            with dev.recorder(samplerate=SR, blocksize=BLK) as r:
                last, chk = time.time(), time.time()
                while not stop.is_set():
                    d = r.record(numframes=BLK); now = time.time()
                    if now - last > 0.6: c.cut()            # 中间断过（设备没出数据）：另起一段，时间戳才准
                    last = now
                    c.feed((d.mean(axis=1) if d.ndim == 2 else d).astype(np.float32), now)
                    if now - chk > 5:                         # 换了耳机/默认设备就重开
                        chk = now
                        if dev_id is None and sc.default_microphone().name != dev.name: break
            c.cut()
        except Exception as e:
            c.err = str(e)[:80]; logf(c.d, c.ch, "出错", repr(e)); c.cut(); time.sleep(2)
    c.cut()

HINT_WIN = {"sys": 180, "mic": 300}      # 有声音却这么多秒没检出人声就提示

def no_voice_hint(ch, el):
    """12-30 那场“会议声音”一直有电平、其实只有底噪，窗口照样显示“已存 N 段”。现在有声音却没检出人声时给提示。"""
    out = []
    for k, win, txt in (("sys", HINT_WIN["sys"], "⚠ 会议声音近 3 分钟有声音但没听到人声：别人在说话时还这样，就是没录到（检查耳机、会议软件的扬声器）"),
                        ("mic", HINT_WIN["mic"], "⚠ 麦克风近 5 分钟没听到你说话：你说过话还这样，就是没录到（检查耳机麦克风）")):
        c = ch[k]; sp = c.speech(win)
        if sp is not None and el > win and time.time() - c.last_sound < 20 and sp < 0.5: out.append(txt)
    return "\n".join(out)

def alive(pid):
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
    if not h: return False
    code = ctypes.c_ulong(); ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code)); ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259

def main():
    headless = "--headless" in sys.argv
    secs = float(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else MAX_HOURS * 3600
    os.makedirs(ROOT, exist_ok=True); runf = os.path.join(ROOT, "running.json")
    try:
        old = json.load(open(runf))
        if alive(old["pid"]):
            if headless: print("已经在记录：" + old["sid"]); return 2
            ctypes.windll.user32.MessageBoxW(0, "已经在记录了（%s 开始）。要结束请在那个小窗口里点“结束并整理”。" % old["sid"], "会议记录", 0x40); return 2
    except Exception: pass
    import numpy, soundcard        # noqa：必须在主线程先 import
    sid = time.strftime("%Y%m%d-%H%M%S"); d = os.path.join(ROOT, "sessions", sid)
    for s in ("tmp", "out"): os.makedirs(os.path.join(d, s), exist_ok=True)
    json.dump({"pid": os.getpid(), "sid": sid}, open(runf, "w"))
    stop = threading.Event(); t_start = time.time(); ch = {"sys": Group(d, "sys"), "mic": Group(d, "mic")}
    for g in ch.values(): threading.Thread(target=scan, args=(g, stop), daemon=True).start()
    why = [""]
    def status(final=False):
        st = {"sid": sid, "start": t_start, "now": time.time(), "final": final, "why": why[0],
              "ch": {k: {"dev": c.dev, "err": c.err, "saved": c.saved, "level": round(c.level, 6), "quiet_s": round(time.time() - c.last_sound),
                         "speech_3m": (lambda v: None if v is None else round(v, 1))(c.speech(HINT_WIN["sys"])), "devs": [x.dev for x in s_alive(c)]} for k, c in ch.items()}, "hint": no_voice_hint(ch, time.time() - t_start)}
        try:
            tmp = os.path.join(d, "status.tmp"); json.dump(st, open(tmp, "w", encoding="utf-8"), ensure_ascii=False); os.replace(tmp, os.path.join(d, "status.json"))
        except Exception: pass
    def should_stop():
        now = time.time()
        if os.path.exists(os.path.join(d, "stop")): why[0] = "远程结束"; return True
        if now - t_start > secs: why[0] = "到时间"; return True
        if now - ch["sys"].last_sound > IDLE_MIN * 60: why[0] = "会议声音 %d 分钟没动静，自动结束" % IDLE_MIN; return True
        return False
    def finish():
        stop.set(); time.sleep(0.5)
        for c in ch.values(): c.cut()
        status(True); open(os.path.join(d, "done"), "w").write(why[0] or "手动结束")
        try: os.remove(runf)
        except Exception: pass
    if headless:
        while not should_stop(): time.sleep(1); status()
        finish(); print(sid); return 0
    import tkinter as tk
    root = tk.Tk(); root.title("会议记录"); root.geometry("340x215+40+40"); root.resizable(False, False)
    if "--min" in sys.argv: root.iconify()          # 测试用：最小化启动，不抢前台
    head = tk.Label(root, text="● 正在记录 00:00:00", font=("Microsoft YaHei UI", 13, "bold"), fg="#b3261e"); head.pack(pady=(10, 2))
    rows = {}
    for k in ("sys", "mic"):
        f = tk.Frame(root); f.pack(fill="x", padx=14, pady=1)
        tk.Label(f, text=NAMES[k], width=10, anchor="w", font=("Microsoft YaHei UI", 9)).pack(side="left")
        cv = tk.Canvas(f, width=120, height=10, bg="#e6e6e6", highlightthickness=0); cv.pack(side="left"); bar = cv.create_rectangle(0, 0, 0, 10, fill="#2a78d6", width=0)
        lab = tk.Label(f, text="", font=("Microsoft YaHei UI", 8), fg="#666"); lab.pack(side="left", padx=6); rows[k] = (cv, bar, lab)
    def end():
        if not why[0]: why[0] = "手动结束"
        head.config(text="正在收尾…", fg="#333"); root.update(); finish(); root.destroy()
    hint = tk.Label(root, text="", font=("Microsoft YaHei UI", 8), fg="#b3261e", wraplength=320, justify="left"); hint.pack(fill="x", padx=10)
    tk.Button(root, text="结束并整理", command=end, font=("Microsoft YaHei UI", 10)).pack(pady=6)
    root.protocol("WM_DELETE_WINDOW", end); tick = [0]
    def upd():
        el = int(time.time() - t_start); head.config(text="● 正在记录 %02d:%02d:%02d" % (el // 3600, el // 60 % 60, el % 60))
        for k, (cv, bar, lab) in rows.items():
            c = ch[k]; import math; w = int(120 * min(1.0, max(0.0, (20 * math.log10(c.level + 1e-9) + (100 if k == "sys" else 70)) / (100 if k == "sys" else 70)))); cv.coords(bar, 0, 0, w, 10)
            q = time.time() - c.last_sound
            lab.config(text=("出错：" + c.err[:14]) if c.err else (("%d 秒没声音" % q + ("（电脑静音了？）" if k == "sys" and q > 60 else "")) if q > 20 else "已存 %d 段" % c.saved), fg="#b3261e" if (c.err or q > 120) else "#666")
        hint.config(text=no_voice_hint(ch, time.time() - t_start))
        tick[0] += 1
        if tick[0] % 10 == 0: status()
        if should_stop(): end(); return
        root.after(300, upd)
    root.after(300, upd); root.mainloop(); return 0

if __name__ == "__main__":
    sys.exit(main())
