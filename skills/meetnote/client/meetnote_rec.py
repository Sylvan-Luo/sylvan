# -*- coding: utf-8 -*-
"""meetnote 笔记本端：把会议里别人的声音（系统播放 loopback）和自己的麦克风分两路录成小段 wav，供 mini 拉走转写。
用法：pythonw meetnote_rec.py            开小窗，点“结束并整理”或关窗结束
      python  meetnote_rec.py --headless [--seconds N]   不开窗（测试/远程启动）
目录：%LOCALAPPDATA%\\meetnote\\sessions\\<开始时间>\\ out\\ch_序号_起始毫秒.wav（16k 单声道），status.json，done（结束标记），stop（放进来就结束）
不联网、不识别，只录音。"""
import sys, os, time, json, threading, wave, ctypes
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
    def __init__(self, ch, d):
        self.ch, self.d, self.buf, self.t0, self.n, self.seq = ch, d, [], None, 0, 0
        self.level, self.last_sound, self.dev, self.err, self.saved, self.lock, self.ref = 0.0, 0.0, "", "", 0, threading.Lock(), 0.0
    def feed(self, x, now):
        import numpy as np
        rms = float(np.sqrt((x * x).mean() + 1e-12)); self.level = rms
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
        gain = 0.3 / pk if (self.ch == "sys" and pk < 0.05) else 1.0           # 系统音量开得小时放大再存
        if gain != 1.0: logf(self.d, self.ch, "段", self.seq + 1, "放大", round(gain, 1))
        a = (np.clip(a * gain, -1, 1) * 32767).astype(np.int16)
        self.seq += 1; name = "%s_%04d_%d.wav" % (self.ch, self.seq, int(t0 * 1000))
        tmp = os.path.join(self.d, "tmp", name)
        with wave.open(tmp, "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(a.tobytes())
        os.replace(tmp, os.path.join(self.d, "out", name)); self.saved += 1

def capture(c, stop):
    import numpy as np, soundcard as sc
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    while not stop.is_set():
        try:
            dev = sc.get_microphone(id=str(sc.default_speaker().name), include_loopback=True) if c.ch == "sys" else sc.default_microphone()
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
                        cur = sc.default_speaker().name if c.ch == "sys" else sc.default_microphone().name
                        if cur != dev.name: break
            c.cut()
        except Exception as e:
            c.err = str(e)[:80]; logf(c.d, c.ch, "出错", repr(e)); c.cut(); time.sleep(2)
    c.cut()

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
    stop = threading.Event(); t_start = time.time(); ch = {k: Chan(k, d) for k in ("sys", "mic")}
    for c in ch.values(): c.last_sound = t_start; threading.Thread(target=capture, args=(c, stop), daemon=True).start()
    why = [""]
    def status(final=False):
        st = {"sid": sid, "start": t_start, "now": time.time(), "final": final, "why": why[0],
              "ch": {k: {"dev": c.dev, "err": c.err, "saved": c.saved, "level": round(c.level, 6), "quiet_s": round(time.time() - c.last_sound)} for k, c in ch.items()}}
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
    root = tk.Tk(); root.title("会议记录"); root.geometry("340x175+40+40"); root.resizable(False, False)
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
    tk.Button(root, text="结束并整理", command=end, font=("Microsoft YaHei UI", 10)).pack(pady=8)
    root.protocol("WM_DELETE_WINDOW", end); tick = [0]
    def upd():
        el = int(time.time() - t_start); head.config(text="● 正在记录 %02d:%02d:%02d" % (el // 3600, el // 60 % 60, el % 60))
        for k, (cv, bar, lab) in rows.items():
            c = ch[k]; import math; w = int(120 * min(1.0, max(0.0, (20 * math.log10(c.level + 1e-9) + (100 if k == "sys" else 70)) / (100 if k == "sys" else 70)))); cv.coords(bar, 0, 0, w, 10)
            q = time.time() - c.last_sound
            lab.config(text=("出错：" + c.err[:14]) if c.err else (("%d 秒没声音" % q + ("（电脑静音了？）" if k == "sys" and q > 60 else "")) if q > 20 else "已存 %d 段" % c.saved), fg="#b3261e" if (c.err or q > 120) else "#666")
        tick[0] += 1
        if tick[0] % 10 == 0: status()
        if should_stop(): end(); return
        root.after(300, upd)
    root.after(300, upd); root.mainloop(); return 0

if __name__ == "__main__":
    sys.exit(main())
