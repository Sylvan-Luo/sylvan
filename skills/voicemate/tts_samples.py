# -*- coding: utf-8 -*-
"""生成 CosyVoice 试听样本（笔记本上跑，Key 从凭据管理器 callcue-dashscope 读，不打印）。
用法：python tts_samples.py 输出目录"""
import ctypes, json, os, sys, time, uuid
from ctypes import wintypes
sys.path.insert(0, os.path.join(os.environ["LOCALAPPDATA"], "callcue"))
from callcue import read_cred
import websocket

VOICES = [("longanwen_v3", "龙安温-优雅知性女"), ("longxiaochun_v3", "龙小淳-知性积极女"),
          ("longyingtao_v3", "龙应桃-温柔淡定女"), ("longanlang_v3", "龙安朗-清爽利落男")]
TEXT = "老板，早上好。今天有三件事等你拍板，最急的是期末组的复习安排，要不要我先念给你听？"
HOSTS = ["wss://dashscope.aliyuncs.com/api-ws/v1/inference"]

def synth(key, voice, out):
    for url in HOSTS:
        ws = websocket.create_connection(url, header=["Authorization: bearer " + key], timeout=15)
        tid = uuid.uuid4().hex
        ws.send(json.dumps({"header": {"action": "run-task", "task_id": tid, "streaming": "duplex"},
            "payload": {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer", "model": "cosyvoice-v3-flash",
                        "parameters": {"text_type": "PlainText", "voice": voice, "format": "mp3", "sample_rate": 24000},
                        "input": {}}}))
        ev = json.loads(ws.recv())
        if ev["header"].get("event") != "task-started":
            print(voice, "启动失败", ev["header"].get("error_code"), ev["header"].get("error_message")); ws.close(); return None
        t0 = time.time(); first = None; buf = b""
        ws.send(json.dumps({"header": {"action": "continue-task", "task_id": tid, "streaming": "duplex"}, "payload": {"input": {"text": TEXT}}}))
        ws.send(json.dumps({"header": {"action": "finish-task", "task_id": tid, "streaming": "duplex"}, "payload": {"input": {}}}))
        while True:
            m = ws.recv()
            if isinstance(m, bytes):
                if first is None: first = time.time() - t0
                buf += m
            else:
                h = json.loads(m)["header"]
                if h.get("event") == "task-finished": break
                if h.get("event") == "task-failed":
                    print(voice, "失败", h.get("error_code"), h.get("error_message")); ws.close(); return None
        ws.close()
        open(out, "wb").write(buf)
        return first, time.time() - t0, len(buf)

key = read_cred("callcue-dashscope")
d = sys.argv[1]; os.makedirs(d, exist_ok=True)
for v, name in VOICES:
    r = synth(key, v, os.path.join(d, "试听-%s.mp3" % name))
    if r: print("%s 首包 %.2fs 整段 %.2fs %dKB" % (name, r[0], r[1], r[2] // 1024))
key = None
