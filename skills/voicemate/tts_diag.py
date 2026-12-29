"""小安 TTS 诊断（不出声）：合成一句话，记录每块到达时间/字节数，存 wav，模拟播放端看会不会断流。
python tts_diag.py 输出目录 [文字]"""
import os, sys, time, json, wave, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voicemate as vm
from callcue import read_cred

def run(outdir, text, stream_text=True):
    key = read_cred("callcue-dashscope")
    chunks, done = [], threading.Event()
    t0 = time.time()
    tts = vm.TTSStream(key, lambda pcm: chunks.append((time.time() - t0, pcm)))
    t_open = time.time() - t0
    if stream_text:       # 模拟大脑流式出字：每 80ms 送几个字
        for i in range(0, len(text), 6):
            tts.feed(text[i:i + 6]); time.sleep(0.08)
    else:
        tts.feed(text)
    tts.finish()
    while not tts.ws.connected is False and time.time() - t0 < 30:
        time.sleep(0.1)
        if chunks and time.time() - t0 - chunks[-1][0] > 3: break
    pcm = b"".join(c for _, c in chunks)
    os.makedirs(outdir, exist_ok=True)
    with wave.open(os.path.join(outdir, "tts_raw.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(vm.TTS_SR); w.writeframes(pcm)
    sizes = [len(c) for _, c in chunks]
    odd = sum(1 for s in sizes if s % 2)
    # 模拟播放：第一块到达就开播，按实时速率消费，统计断流
    play_t, under, gap_total = None, 0, 0.0
    for t, c in chunks:
        dur = len(c) / 2 / vm.TTS_SR
        if play_t is None: play_t = t
        if t > play_t: under += 1; gap_total += t - play_t; play_t = t
        play_t += dur
    print(json.dumps({"连接": round(t_open, 2), "首块": round(chunks[0][0], 2) if chunks else None, "块数": len(chunks),
                      "奇数字节块": odd, "块大小min/max": [min(sizes), max(sizes)] if sizes else None,
                      "音频秒数": round(len(pcm) / 2 / vm.TTS_SR, 2), "立即开播断流次数": under, "断流总时长": round(gap_total, 2),
                      "到达时刻": [round(t, 2) for t, _ in chunks[:40]]}, ensure_ascii=False))

if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "好的，我查了一下，量化组长今天上午在跑因子回测，下午整理了样本外结果，目前有三个因子通过了检验，晚上会交组日报。还有什么要我做的吗？")
