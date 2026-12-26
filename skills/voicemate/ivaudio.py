# -*- coding: utf-8 -*-
"""面试模式自测音频（笔记本上跑；Key 从凭据管理器读，不打印）：两个合成音色，一个当老板、一个当面试官。
python ivaudio.py 输出目录  → enroll.wav（老板音色登记用）、off_mic.wav（线下：两人都进麦克风）、
on_lb.wav（线上：面试官从电脑播放）、on_mic.wav（线上：麦克风里是老板 + 外放漏进来的面试官小声）"""
import json, os, sys, time, uuid, wave
sys.path.insert(0, os.path.join(os.environ["LOCALAPPDATA"], "callcue"))
from callcue import read_cred
import numpy as np, websocket

BOSS, IVR = "longanlang_v3", "longcheng_v3"
ENROLL = ["今天是十二月二十三号，我在用语音助理小安。", "请帮我看一下总控台有没有要我拍板的请示。",
          "把桌面上课程作业文件夹里的报告打开给我看看。", "量化组和期末组最近的进展，用两三句话说给我听。",
          "这段话只用来登记我的声纹，只存在这台笔记本上。", "一二三四五六七八九十，春夏秋冬，东南西北。"]
TALK = [("i", "你好，欢迎来面试。先简单介绍一下你自己吧。"),
        ("b", "面试官您好，我叫老板，是（学校院系）的本科生，主要做人工智能和量化研究。"),
        ("i", "好的。那你讲讲分位数回归那个项目，主要解决什么问题？"),
        ("b", "这个项目是用分位数神经网络预测A股的左尾风险，再和历史模拟法做样本外对比。"),
        ("i", "那样本外是怎么划分的？怎么避免用到未来的信息？"),
        ("b", "我们用滚动窗口，训练、验证、测试按时间先后切开。"),
        ("i", "最后问一下，你期望的实习薪资是多少，一周能来几天？")]

def synth(key, voice, text):
    ws = websocket.create_connection("wss://dashscope.aliyuncs.com/api-ws/v1/inference", header=["Authorization: bearer " + key], timeout=20)
    tid = uuid.uuid4().hex
    ws.send(json.dumps({"header": {"action": "run-task", "task_id": tid, "streaming": "duplex"},
        "payload": {"task_group": "audio", "task": "tts", "function": "SpeechSynthesizer", "model": "cosyvoice-v3-flash",
                    "parameters": {"text_type": "PlainText", "voice": voice, "format": "pcm", "sample_rate": 16000}, "input": {}}}))
    assert json.loads(ws.recv())["header"].get("event") == "task-started"
    ws.send(json.dumps({"header": {"action": "continue-task", "task_id": tid, "streaming": "duplex"}, "payload": {"input": {"text": text}}}))
    ws.send(json.dumps({"header": {"action": "finish-task", "task_id": tid, "streaming": "duplex"}, "payload": {"input": {}}}))
    buf = b""
    while True:
        m = ws.recv()
        if isinstance(m, bytes): buf += m
        else:
            h = json.loads(m)["header"]
            if h.get("event") == "task-finished": break
            if h.get("event") == "task-failed": raise RuntimeError(h.get("error_code"))
    ws.close()
    return np.frombuffer(buf, np.int16)

def sil(sec): return np.zeros(int(16000 * sec), np.int16)
def save(path, a):
    w = wave.open(path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(a.astype(np.int16).tobytes()); w.close()

# 老板 12-26 实测反馈后的场景：连问三句、一个词的追问、带停顿的长问题、纯附和、答案还在出时又问一句
TALK2 = [("i", ["你先简单介绍一下自己。", "你为什么想来我们组？", "还有，你最近在读什么论文？"], 0.35, 7.0),
         ("b", ["好的，我叫老板，（学校院系）大三，主要对GPU算子和自我改进感兴趣。"], 0, 1.5),
         ("i", ["Triton？"], 0, 5.0),
         ("i", ["那你说一下，", "注意力机制里为什么要除以根号d？"], 1.0, 6.0),
         ("i", ["好的。"], 0, 4.0),
         ("i", ["嗯，明白。"], 0, 4.0),
         ("i", ["什么是卷积神经网络？"], 0, 1.8),
         ("i", ["那池化层是干嘛的？"], 0, 6.0),
         ("i", ["具体说说"], 0, 6.0)]

def talk2(key, out):
    seq = [sil(1.0)]
    for who, sents, pause, gap in TALK2:
        v = IVR if who == "i" else BOSS
        for k, t in enumerate(sents):
            seq.append(synth(key, v, t))
            if k < len(sents) - 1: seq.append(sil(pause))
        seq.append(sil(gap))
    save(os.path.join(out, "talk2.wav"), np.concatenate(seq))

if __name__ == "__main__":
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    key = read_cred("callcue-dashscope")
    if "--talk2" in sys.argv:
        talk2(key, out); print("ok talk2"); sys.exit(0)
    save(os.path.join(out, "enroll.wav"), np.concatenate([np.concatenate([synth(key, BOSS, t), sil(0.6)]) for t in ENROLL]))
    off, lb, onm = [sil(1.0)], [sil(1.0)], [sil(1.0)]
    for who, t in TALK:
        a = synth(key, IVR if who == "i" else BOSS, t)
        gap = sil(5.0 if who == "i" else 1.5)          # 面试官问完：留 5 秒给老板看回答再开口
        off += [a, gap]
        if who == "i": lb += [a, gap]; onm += [(a * 0.25).astype(np.int16), gap]       # 外放漏进麦克风的小声面试官
        else: lb += [sil(len(a) / 16000), gap]; onm += [a, gap]
    key = None
    save(os.path.join(out, "off_mic.wav"), np.concatenate(off))
    save(os.path.join(out, "on_lb.wav"), np.concatenate(lb)); save(os.path.join(out, "on_mic.wav"), np.concatenate(onm))
    print("ok", out)
