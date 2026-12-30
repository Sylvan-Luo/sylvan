"""meetnote 转写（mini，本地 mlx-whisper，不联网）：python transcribe.py 会话目录 [--final]
把 audio/*.wav 里还没识别的段识别成 asr/<名>.json，再重排出 transcript.md。麦克风那路先去掉扬声器漏进来的会议声音。"""
import sys, os, re, json, glob, wave, time
import numpy as np
SR, HOP = 16000, 800
BAD = re.compile(r'字幕|谢谢观看|请不吝|点赞|订阅|明镜|小铃铛|Amara|by索兰娅|優優獨播|MING PAO')
def load(p):
    with wave.open(p) as w: return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
def meta(p):
    m = re.match(r'(sys|mic)_(\d+)_(\d+)\.wav$', os.path.basename(p)); return m.group(1), int(m.group(3)) / 1000
def env(a):
    n = len(a) // HOP; return np.sqrt((a[:n * HOP].reshape(n, HOP) ** 2).mean(1) + 1e-12)
def dilate(x, k=3):
    y = x.copy()
    for i in range(1, k + 1): y[i:] = np.maximum(y[i:], x[:-i]); y[:-i] = np.maximum(y[:-i], x[i:])
    return y
def de_echo(mic, t0, sysfiles):
    """麦克风里和会议声音同步、又不比它响多少的部分当成外放漏音，静掉。回声强度按这一段自己估。"""
    s = np.zeros(len(mic), np.float32); t1 = t0 + len(mic) / SR
    for p, st in sysfiles:
        a = None
        if st < t1 and st + os.path.getsize(p) / 2 / SR > t0:
            a = load(p); i = int(round((st - t0) * SR)); lo, hi = max(i, 0), min(i + len(a), len(mic))
            if hi > lo: s[lo:hi] = a[lo - i:hi - i]
    em, es = env(mic), dilate(env(s)); act = es > max(0.002, 0.08 * float(np.percentile(es, 95)))
    g = float(np.median(em[act] / es[act])) if act.sum() >= 40 else 0.33
    mute = act & (em < 3 * max(g, 0.02) * es); out = mic.copy()
    for i in np.nonzero(mute)[0]: out[i * HOP:(i + 1) * HOP] = 0
    return out, round(g, 3), int(mute.sum())
def main():
    d = sys.argv[1]; final = '--final' in sys.argv; os.makedirs(f'{d}/asr', exist_ok=True)
    files = sorted(glob.glob(f'{d}/audio/*.wav'), key=lambda p: meta(p)[1]); sysf = [(p, meta(p)[1]) for p in files if meta(p)[0] == 'sys']
    newest = max([t for _, t in sysf], default=0); todo = []
    for p in files:
        ch, t0 = meta(p)
        if os.path.exists(f'{d}/asr/{os.path.basename(p)}.json'): continue
        if ch == 'mic' and not final and newest < t0 + os.path.getsize(p) / 2 / SR and time.time() - t0 < 600: continue   # 等同一时段的会议声音到齐
        todo.append(p)
    if todo:
        import mlx_whisper
        hot = ''
        for f in (f'{d}/hotwords.txt', os.path.expanduser('~/data/tools/meetnote/hotwords.txt')):
            if os.path.exists(f): hot = open(f).read().strip(); break
        repo = os.environ.get('MEETNOTE_ASR', 'mlx-community/whisper-large-v3-turbo'); prev = {'sys': '', 'mic': ''}
        for p in todo:
            ch, t0 = meta(p); a = load(p); info = {}
            if ch == 'mic': a, info['echo_gain'], info['muted'] = de_echo(a, t0, sysf)
            segs = []
            if (env(a) > (0.004 if ch == 'mic' else 0.001)).sum() >= 6:
                pk = float(np.abs(a).max())
                if pk < 0.1: a = a * (0.3 / pk)
                r = mlx_whisper.transcribe(a, path_or_hf_repo=repo, language='zh', condition_on_previous_text=False, temperature=0.0, no_speech_threshold=0.6,
                                           initial_prompt='以下是普通话的会议讨论，使用简体中文。' + (f'常见词：{hot}。' if hot else '') + prev[ch][-80:])
                for s in r.get('segments', []):
                    tx = s['text'].strip()
                    if not tx or s.get('no_speech_prob', 0) >= 0.8 or s.get('compression_ratio', 0) > 2.6 or s.get('avg_logprob', 0) < -1.3 or BAD.search(tx): continue
                    segs.append({'s': round(float(s['start']), 2), 'e': round(float(s['end']), 2), 'text': tx})
                if segs: prev[ch] = ''.join(x['text'] for x in segs)
            json.dump(dict(ch=ch, t0=t0, dur=len(a) / SR, segs=segs, **info), open(f'{d}/asr/{os.path.basename(p)}.json', 'w'), ensure_ascii=False)
    build(d); print(len(todo))
def dedup(S):
    """12-30 起会议声音、麦克风都是每个设备各录一路（蓝牙耳机 Hands-Free 和默认设备同时录），同一句话可能录到两遍：
    同一路、时间重叠过半、文字相近的只留字多的那条。"""
    from difflib import SequenceMatcher
    out = []
    for it in S:
        s, e, ch, tx = it; dup = False
        for j in range(len(out) - 1, -1, -1):
            s2, e2, ch2, tx2 = out[j]
            if e2 < s - 30: break
            if ch2 != ch: continue
            ov = min(e, e2) - max(s, s2)
            if ov > 0.5 * max(0.3, min(e - s, e2 - s2)) and SequenceMatcher(None, tx, tx2).ratio() > 0.5:
                if len(tx) > len(tx2): out[j] = it
                dup = True; break
        if not dup: out.append(it)
    return out
def build(d):
    S = []
    for f in glob.glob(f'{d}/asr/*.json'):
        j = json.load(open(f)); S += [(j['t0'] + s['s'], j['t0'] + s['e'], j['ch'], s['text']) for s in j['segs']]
    if not S: return
    S = dedup(sorted(S)); files = glob.glob(f'{d}/audio/*.wav'); t00 = min(meta(p)[1] for p in files); paras = []
    for s, e, ch, tx in S:
        if paras and paras[-1][2] == ch and s - paras[-1][1] < 2.5 and len(paras[-1][3]) < 220: paras[-1][1] = e; paras[-1][3] += ('' if re.match(r'[，。？！、,.?!]', tx) else ' ') + tx
        else: paras.append([s, e, ch, tx])
    L = [f'# 会议转写 {os.path.basename(d.rstrip("/"))}', '', f'开始 {time.strftime("%Y-%m-%d %H:%M", time.localtime(t00))}（mini 时间），到 {time.strftime("%H:%M", time.localtime(S[-1][1]))}；“会议”= 电脑里放出来的声音（所有其他人，分不出是谁），“我”= 麦克风。机器识别，专有名词和数字可能有错。', '']
    for s, e, ch, tx in paras:
        r = int(s - t00); L.append(f'[{r // 3600:02d}:{r // 60 % 60:02d}:{r % 60:02d}] **{"会议" if ch == "sys" else "我"}**：{tx}')
    open(f'{d}/transcript.md', 'w').write('\n\n'.join(L) + '\n')
if __name__ == '__main__': main()
