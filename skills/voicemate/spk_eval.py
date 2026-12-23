"""声纹区分度测试：每个音色用 3 句登记、其余句子测试；统计识别正确率、误认率（冒认）、陌生人被拒率。
用法：~/.venvs/spk/bin/python spk_eval.py 样本目录 模型.onnx"""
import glob, os, sys, numpy as np, soundfile as sf, sherpa_onnx
d, model = sys.argv[1], sys.argv[2]
ex = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=model, num_threads=2))
def emb(a):
    s = ex.create_stream(); s.accept_waveform(16000, a.astype(np.float32)); s.input_finished()
    v = np.array(ex.compute(s)); return v / np.linalg.norm(v)
rng = np.random.default_rng(0)
def noisy(a, snr=15):
    p = np.mean(a ** 2); return a + rng.normal(0, np.sqrt(p / 10 ** (snr / 10)), a.shape)
files = sorted(glob.glob(os.path.join(d, "*.wav")))
voices = sorted({os.path.basename(f).rsplit("_", 1)[0] for f in files})
clips = {v: [sf.read(os.path.join(d, "%s_%d.wav" % (v, i)))[0] for i in range(8)] for v in voices}
for cond in ("干净", "加噪 15dB"):
    f = (lambda a: a) if cond == "干净" else noisy
    enr = {}
    for v in voices:
        e = np.mean([emb(f(c)) for c in clips[v][:3]], 0); enr[v] = e / np.linalg.norm(e)
    tests = [(v, emb(f(c))) for v in voices for c in clips[v][3:]]
    gen = [float(e @ enr[v]) for v, e in tests]
    imp = [float(e @ enr[u]) for v, e in tests for u in voices if u != v]
    top1 = np.mean([max(voices, key=lambda u: e @ enr[u]) == v for v, e in tests])
    print("【%s】%d 个音色，%d 句测试；本人相似度 平均 %.2f（最低 %.2f），别人 平均 %.2f（最高 %.2f）；最像的就是本人：%.1f%%" %
          (cond, len(voices), len(tests), np.mean(gen), min(gen), np.mean(imp), max(imp), top1 * 100))
    for hi, lo in ((0.75, 0.60), (0.70, 0.55), (0.65, 0.50)):
        acc = np.mean([g >= hi for g in gen]); far = np.mean([i >= hi for i in imp]); mid = np.mean([lo <= i < hi for i in imp])
        print("   阈值 认定≥%.2f：本人认出率 %.1f%%，别人被误认成此人 %.2f%%，别人落在“认不准”区 %.1f%%" % (hi, acc * 100, far * 100, mid * 100))
    # 陌生人：每次把一个音色当没登记的人，看会不会被认成任何已登记的人
    fa = []
    for x in voices:
        for v, e in tests:
            if v == x: fa.append(max(float(e @ enr[u]) for u in voices if u != x))
    for hi in (0.75, 0.70, 0.65):
        print("   陌生人（没登记的人）被认成某个登记者（≥%.2f）：%.2f%%" % (hi, np.mean([s >= hi for s in fa]) * 100))
