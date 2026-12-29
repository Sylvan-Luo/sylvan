"""小安播放实测（笔记本上跑；会从扬声器出声，先经组长批准、老板不在时跑）。
python playtest.py tts_raw.wav 输出目录 [--mic]
  旧版/新版播放器各放一遍同一段合成语音（按真实到达节奏分块送入，同时跑声纹模型制造 CPU 竞争），
  录系统声音（loopback）存成 old.wav / new.wav；--mic 时再开麦克风+阿里云识别，统计旧规则/新规则各会误打断几次（不真打断、不发大脑）。"""
import os, sys, time, wave, threading, queue, re, ctypes
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, soundcard as sc
import voicemate as vm
from callcue import read_cred, AliyunASR, capture, logf

TTS_SR = vm.TTS_SR

class OldPlayer:                          # 12-29 以前的播放器（原样）
    def __init__(self, mute=False):
        self.q, self.mute, self.gen, self.last_audio = queue.Queue(), mute, 0, 0.0
        threading.Thread(target=self._run, daemon=True).start()
    @property
    def playing(self): return not self.q.empty() or time.time() - self.last_audio < 0.4
    def put(self, gen, pcm):
        if gen == self.gen: self.q.put((gen, pcm))
    def stop(self):
        self.gen += 1
        with self.q.mutex: self.q.queue.clear()
    def _run(self):
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        spk = sc.default_speaker()
        with spk.player(samplerate=TTS_SR, channels=1, blocksize=1200) as p:
            while True:
                g, pcm = self.q.get()
                if g != self.gen: continue
                a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
                for i in range(0, len(a), 1200):
                    if g != self.gen: break
                    p.play(a[i:i + 1200]); self.last_audio = time.time()

def loopback_rec(stop, out):
    ctypes.windll.ole32.CoInitializeEx(None, 0)
    dev = sc.get_microphone(id=str(sc.default_speaker().name), include_loopback=True)
    with dev.recorder(samplerate=TTS_SR, blocksize=480) as r:
        while not stop.is_set():
            d = r.record(numframes=480); out.append(d.mean(axis=1) if d.ndim == 2 else d)

def cpu_load(stop):                       # 和真实窗口一样在后台算声纹
    try:
        spk = vm.Speakers()
        x = np.random.randn(16000 * 2).astype(np.float32) * 0.05
        while not stop.is_set():
            try: spk.embed(x) if hasattr(spk, "embed") else spk.identify(x)
            except Exception: pass
            time.sleep(0.05)
    except Exception as e: print("cpu_load", e)

def feed(pl, pcm):
    gen = pl.gen; first = int(TTS_SR * 1.0) * 2; pos = 0; t0 = time.time()
    sched, tt = [(0.0, first)], 0.25
    while sched[-1][1] < len(pcm):
        if abs(tt - 1.1) < 0.1: tt += 0.9
        sched.append((tt, min(len(pcm), sched[-1][1] + int(TTS_SR * 0.4) * 2))); tt += 0.2
    last = 0
    for t, end in sched:
        while time.time() - t0 < t: time.sleep(0.002)
        for k in range(last, end, 1280): pl.put(gen, pcm[k:min(end, k + 1280)])
        last = end

def one(label, P, pcm, outdir):
    stop, rec = threading.Event(), []
    threading.Thread(target=loopback_rec, args=(stop, rec), daemon=True).start()
    threading.Thread(target=cpu_load, args=(stop,), daemon=True).start()
    time.sleep(0.8); pl = P(False); time.sleep(0.3)
    feed(pl, pcm); time.sleep(len(pcm) / 2 / TTS_SR - 1.0)
    while pl.playing: time.sleep(0.1)
    time.sleep(0.8); stop.set(); time.sleep(0.2)
    a = np.concatenate(rec) if rec else np.zeros(1, np.float32)
    nz = np.nonzero(np.abs(a) > 1e-3)[0]; seg = a[nz[0]:nz[-1]] if len(nz) else a
    # 在有声段里找“突然掉到静音”的洞（>15ms 全零 = 断流）
    z = (np.abs(seg) < 1e-5).astype(np.int8); holes = 0; run = 0
    for v in z:
        if v: run += 1
        else:
            if run > TTS_SR * 0.015: holes += 1
            run = 0
    with wave.open(os.path.join(outdir, label + ".wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(TTS_SR); w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    print("%s：录到 %.1f 秒，有声段内的全零空洞 %d 个" % (label, len(a) / TTS_SR, holes))

def mic_test(pcm, spoken):
    key = read_cred("callcue-dashscope"); res = {"old": 0, "new": 0, "parts": []}
    pl = vm.Player(False)
    norm = vm.norm; STOPW = vm.Core.STOPW if hasattr(vm, "Core") else re.compile(r"停|等一下|别说了")
    def old_rule(t):
        t2, ref = norm(t), norm(spoken)
        if len(t2) < 2: return False
        return not (sum(c in ref for c in t2) / len(t2) >= 0.6)
    def new_rule(t):
        t2, ref = norm(t), norm(spoken)
        if STOPW.search(t2): return True
        if len(t2) < 4: return False
        return not (sum(c in ref for c in t2) / len(t2) >= 0.5)
    def on_partial(t):
        if not t: return
        res["parts"].append(t); res["old"] += old_rule(t); res["new"] += new_rule(t)
    asr = AliyunASR(key, on_partial, on_partial, lambda *a: None)
    stop = threading.Event()
    threading.Thread(target=capture, args=("me", lambda f, st: f is not None and asr.feed(f), stop), daemon=True).start()
    time.sleep(1.5); feed(pl, pcm); time.sleep(len(pcm) / 2 / TTS_SR + 1.5); stop.set()
    print("麦克风回声测试：识别到 %d 条片段；旧规则会误打断 %d 次，新规则 %d 次" % (len(res["parts"]), res["old"], res["new"]))
    print("  片段:", " | ".join(res["parts"][-15:]))

if __name__ == "__main__":
    wav, outdir = sys.argv[1], sys.argv[2]; os.makedirs(outdir, exist_ok=True)
    w = wave.open(wav); pcm = w.readframes(w.getnframes())
    one("old", OldPlayer, pcm, outdir); time.sleep(1); one("new", vm.Player, pcm, outdir)
    if "--mic" in sys.argv:
        mic_test(pcm, "好的，我查了一下，量化组长今天上午在跑因子回测，下午整理了样本外结果，目前有三个因子通过了检验，晚上会交组日报。还有什么要我做的吗？")
