"""meetnote 录音端离线测试（笔记本上跑，不碰真实声卡、不录真实声音）：用假 soundcard 跑 meetnote_rec.py --headless。
python fake_sc_test.py 客户端目录 speech.wav
假设备：扬声器（只有底噪）、耳机 Hands-Free（第 5 秒出现、放 speech.wav、第 30 秒消失、第 38 秒又出现）、
一个每 4 秒卡 3 秒的静默端点；麦克风阵列（底噪）、耳机麦克风（跟 Hands-Free 同进同出，放 speech.wav 小一点）。"""
import sys, os, time, types, wave, tempfile, json, glob, threading
import numpy as np
cli, wav = sys.argv[1], sys.argv[2]
tmp = tempfile.mkdtemp(prefix="mn_fake_"); os.environ["LOCALAPPDATA"] = tmp       # 会话目录放临时目录，不进真的 sessions
w = wave.open(wav); SP = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
if w.getframerate() != 16000: SP = np.interp(np.arange(0, len(SP), w.getframerate() / 16000), np.arange(len(SP)), SP).astype(np.float32)
T0 = time.time(); rng = np.random.default_rng(1)
def present(name):
    t = time.time() - T0
    if "Hands-Free" in name: return 5 <= t < 30 or t >= 38
    return True
class Rec:
    def __init__(self, dv): self.dv, self.pos, self.next = dv, 0, time.time()
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def record(self, numframes):
        self.next += numframes / 16000; time.sleep(max(0, self.next - time.time()))
        if not present(self.dv.name): raise RuntimeError("Error 0x88890004 device invalidated")
        if self.dv.kind == "stall" and int(time.time() - T0) % 4 == 0: time.sleep(3); self.next = time.time()
        if self.dv.kind in ("speech", "speech_mic"):
            seg = SP[self.pos:self.pos + numframes]; self.pos = (self.pos + numframes) % (len(SP) - numframes)
            x = seg * (1.0 if self.dv.kind == "speech" else 0.3) + rng.normal(0, 0.002, numframes).astype(np.float32)
        elif self.dv.kind == "stall": x = np.zeros(numframes, np.float32)
        else: x = rng.normal(0, 0.003, numframes).astype(np.float32)
        return np.stack([x, x], 1)
class Dev:
    def __init__(self, id, name, lb, kind): self.id, self.name, self.isloopback, self.kind = id, name, lb, kind
    def recorder(self, samplerate, blocksize): return Rec(self)
DEVS = [Dev("L1", "扬声器 (假)", True, "noise"), Dev("L2", "耳机 (假 Hands-Free)", True, "speech"), Dev("L3", "静默端点 (假)", True, "stall"),
        Dev("M1", "麦克风阵列 (假)", False, "noise"), Dev("M2", "耳机麦克风 (假 Hands-Free)", False, "speech_mic")]
sc = types.ModuleType("soundcard")
sc.all_microphones = lambda include_loopback=False: [d for d in DEVS if present(d.name) and (include_loopback or not d.isloopback)]
def gm(id, include_loopback=False):
    for d in DEVS:
        if d.id == id and present(d.name): return d
    raise RuntimeError("no such device")
sc.get_microphone = gm
sc.default_microphone = lambda: DEVS[3]
sc.default_speaker = lambda: DEVS[0]
sys.modules["soundcard"] = sc
sys.path.insert(0, cli); sys.argv = ["meetnote_rec.py", "--headless", "--seconds", "50"]
import meetnote_vad as mv
METERS = []
class DbgMeter(mv.SpeechMeter):
    def __init__(self): super().__init__(); self.nfeed, self.maxabs = 0, 0.0; METERS.append(self)
    def feed(self, x, now=None):
        self.nfeed += len(x); self.maxabs = max(self.maxabs, float(np.abs(x).max())); super().feed(x, now)
mv.SpeechMeter = DbgMeter
import meetnote_rec as m
m.MIN_S, m.MAX_S = 8, 12                      # 测试用短段
m.HINT_WIN = {"sys": 12, "mic": 12}           # 测试用短窗口
snap = {}
def watch():
    while True:
        time.sleep(1); t = int(time.time() - T0)
        for f in glob.glob(os.path.join(tmp, "meetnote", "sessions", "*", "status.json")):
            try: snap[t] = json.load(open(f, encoding="utf-8"))
            except Exception: pass
threading.Thread(target=watch, daemon=True).start()
m.main()
sess = glob.glob(os.path.join(tmp, "meetnote", "sessions", "*"))[0]
print("== rec.log"); print(open(os.path.join(sess, "rec.log"), encoding="utf-8").read())
outs = sorted(os.path.basename(p) for p in glob.glob(os.path.join(sess, "out", "*.wav")))
print("== 存的段", len(outs), outs)
for t in (4, 12, 22, 33, 45):
    st = snap.get(t) or snap.get(t + 1)
    if st: print("== t=%d" % t, json.dumps({k: {"devs": v.get("devs"), "speech_3m": v.get("speech_3m"), "saved": v["saved"]} for k, v in st["ch"].items()}, ensure_ascii=False), "提示:", st.get("hint", "")[:60])
for i, mt in enumerate(METERS): print("meter", i, "喂了 %.1f 秒" % (mt.nfeed / 16000), "最大幅度 %.2f" % mt.maxabs, "人声 %.1f 秒" % sum(d for _, d in mt.segs), "ok", mt.ok, getattr(mt, "err", ""), [(round(t - T0, 1), round(d, 1)) for t, d in mt.segs][:12])
import shutil; shutil.rmtree(tmp, ignore_errors=True)
