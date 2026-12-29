"""播放器离线对比（mini 上跑，不出声）：假声卡按实时速率消费，统计断流和咔哒声。
python test/player_sim.py tts_raw.wav 输出目录"""
import sys, os, types, time, threading, random, wave, importlib.util
import numpy as np
SR = 24000
class FakeDev:
    def __init__(self, buf):
        self.buf_frames, self.q, self.out, self.lock = buf, 0, [], threading.Lock()
        self.under = 0; self.t = time.time(); self.pending = []
        self.run = True; threading.Thread(target=self._clock, daemon=True).start()
    def _clock(self):                       # 每 10ms 消费 240 帧（声卡引擎周期）
        nxt = time.time()
        while self.run:
            nxt += 0.01; time.sleep(max(0, nxt - time.time()))
            with self.lock:
                need = 240; got = []
                while self.pending and need:
                    a = self.pending[0]; k = min(need, len(a)); got.append(a[:k]); need -= k
                    if k == len(a): self.pending.pop(0)
                    else: self.pending[0] = a[k:]
                    self.q -= k
                if need and self.playing_flag: self.under += 1
                if got: self.out.append(np.concatenate(got))
                if need: self.out.append(np.zeros(need, np.float32))
                self.playing_flag = bool(self.pending)
    playing_flag = False
    def _render_available_frames(self): return self.buf_frames - self.q
    def play(self, a):
        a = np.asarray(a, np.float32).ravel()
        while len(a):
            with self.lock: free = self.buf_frames - self.q
            if free <= 0: time.sleep(0.001); continue
            k = min(free, len(a))
            with self.lock: self.pending.append(a[:k]); self.q += k; self.playing_flag = True
            a = a[k:]
    def __enter__(self): return self
    def __exit__(self, *e): self.run = False

def load_player(src, buf_holder):
    sc = types.ModuleType("soundcard")
    class Spk:
        name = "fake"
        def player(self, samplerate, channels, blocksize):
            d = FakeDev(blocksize); buf_holder.append(d); return d
    sc.default_speaker = lambda: Spk()
    sys.modules["soundcard"] = sc
    import ctypes
    ctypes.windll = types.SimpleNamespace(ole32=types.SimpleNamespace(CoInitializeEx=lambda *a: 0),
                                          kernel32=types.SimpleNamespace(SetThreadPriority=lambda *a: 0, GetCurrentThread=lambda: 0))
    code = open(src, encoding="utf-8").read()
    i, j = code.index("class Player:"), code.index("# ---------------- 声纹")
    ns = {"TTS_SR": SR, "threading": threading, "time": time, "queue": __import__("queue"), "logf": lambda *a: print("   log:", *a)}
    exec(code[i:j], ns)
    return ns["Player"]

def stall_thread(stop):                     # 模拟识别/声纹/界面线程抢 GIL：随机 30–120ms 的纯 Python 计算
    while not stop.is_set():
        time.sleep(random.uniform(0.05, 0.3))
        t = time.time(); x = 0
        while time.time() - t < random.uniform(0.03, 0.12): x += 1

def run(src, pcm, label, outdir, interrupt_at=None):
    random.seed(1)
    holder = []; P = load_player(src, holder); pl = P(False)
    while not holder: time.sleep(0.01)
    stop = threading.Event(); threading.Thread(target=stall_thread, args=(stop,), daemon=True).start()
    # 按诊断里的到达节奏：前 1 秒音频在 0.15 秒内到，之后每 0.2 秒到 0.4 秒音频（比实时快），中间有一次 0.9 秒空档
    t0 = time.time(); pos = 0; first = int(SR * 1.0) * 2
    sched = [(0.0, first)]; tt = 0.25
    while pos < len(pcm):
        pos = sched[-1][1]; step = int(SR * 0.4) * 2
        if abs(tt - 1.1) < 0.1: tt += 0.9
        sched.append((tt, min(len(pcm), pos + step))); tt += 0.2
    last = 0
    for t, end in sched:
        while time.time() - t0 < t: time.sleep(0.002)
        if interrupt_at and t >= interrupt_at: pl.stop(); break
        for k in range(last, end, 1280): pl.put(pl.gen, pcm[k:min(end, k + 1280)])
        last = end
    time.sleep(len(pcm) / 2 / SR - (time.time() - t0) + 2.0 if not interrupt_at else 1.0)
    stop.set(); d = holder[0]; d.run = False; time.sleep(0.05)
    out = np.concatenate(d.out); nz = np.nonzero(np.abs(out) > 1e-4)[0]
    seg = out[nz[0]:nz[-1] + 1] if len(nz) else out
    jumps = np.abs(np.diff(seg)); big = int((jumps > 0.35).sum())
    with wave.open(os.path.join(outdir, label + ".wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes())
    print("%-14s 声卡缓冲 %3dms  播放中断流(10ms 周期) %3d 次  大跳变 %d  末尾样本 %.4f" % (label, d.buf_frames * 1000 // SR, d.under, big, float(seg[-1]) if len(seg) else 0))

if __name__ == "__main__":
    wav, outdir = sys.argv[1], sys.argv[2]; os.makedirs(outdir, exist_ok=True)
    w = wave.open(wav); pcm = w.readframes(w.getnframes())
    here = os.path.dirname(os.path.abspath(__file__))
    run(sys.argv[3], pcm, "old", outdir); run(os.path.join(here, "..", "voicemate.py"), pcm, "new", outdir)
    run(sys.argv[3], pcm, "old_interrupt", outdir, interrupt_at=3.0); run(os.path.join(here, "..", "voicemate.py"), pcm, "new_interrupt", outdir, interrupt_at=3.0)
