# -*- coding: utf-8 -*-
"""meetnote 人声检测（笔记本本地，不联网）：用 sherpa-onnx 自带的 Silero VAD 看一路录音里最近有没有人声。
12-30 腾讯会议那场“会议声音”一直有电平、其实只有底噪，窗口显示“已存 N 段”，谁也没发现。有了它，窗口能提示“只有底噪、没听到人声”。
模型 silero_vad.onnx（约 640 KB）和本文件放在同一目录（meetnote install 一起推过去）。
sherpa_onnx 或模型缺了就不检测（speech() 返回 None），录音照常。
实测（12-30 那场的录音）：底噪段判为 0–1% 人声；合成对话判为 50%；人声压到 0.02 峰值混底噪也能检出。"""
import os, time, threading
from collections import deque

MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "silero_vad.onnx")
SR = 16000

class SpeechMeter:
    """feed(16k 单声道 float32) → 记下检出的人声段；speech(窗口秒) 返回最近这么多秒里的人声秒数（不可用时 None）。"""
    def __init__(self):
        self.ok, self.lock, self.segs, self.t0 = False, threading.Lock(), deque(maxlen=2000), time.time()
        try:
            import sherpa_onnx
            if not os.path.exists(MODEL): return
            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = MODEL; cfg.silero_vad.threshold = 0.5
            cfg.silero_vad.min_speech_duration = 0.25; cfg.silero_vad.min_silence_duration = 0.3
            cfg.sample_rate = SR; cfg.num_threads = 1
            self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
            self.rest, self.ok, self.cur = None, True, None
        except Exception:
            self.ok = False

    def feed(self, x, now=None):
        if not self.ok: return
        import numpy as np
        now = now or time.time()
        try:
            if self.rest is not None and len(self.rest): x = np.concatenate([self.rest, x])
            n = len(x) // 512 * 512
            for i in range(0, n, 512): self.vad.accept_waveform(x[i:i + 512])
            self.rest = x[n:]
            while not self.vad.empty():
                dur = len(self.vad.front.samples) / SR; self.vad.pop()
                with self.lock: self.segs.append((now, dur))
            sp = self.vad.is_speech_detected()                 # 正在说的这段还没说完、没上报，也要算上
            with self.lock: self.cur = (self.cur or now) if sp else None
        except Exception as e:
            self.ok, self.err = False, repr(e)

    def speech(self, window):
        if not self.ok: return None
        now = time.time(); cut = now - window
        with self.lock:
            done = sum(d for t, d in self.segs if t >= cut)
            return done + (now - max(self.cur, cut) if self.cur else 0.0)

    def age(self):
        return time.time() - self.t0
