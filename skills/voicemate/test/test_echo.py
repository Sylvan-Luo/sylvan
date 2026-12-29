"""回声/插话规则单元测试（mini 上跑，所有副作用换成假的：不出声、不录音、不连大脑、不弹窗）。"""
import sys, os, time, types
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(here), os.path.expanduser("~/tools/callcue/client")]
import voicemate as vm

class FakePlayer:
    def __init__(self, playing): self._p, self.last_audio, self.gen, self.stopped = playing, time.time() if playing else 0.0, 0, 0
    @property
    def playing(self): return self._p
    def stop(self): self.stopped += 1
class FakeSpk:
    def __init__(self, level, score): self.prints, self.r = {vm.OWNER: []}, {"level": level, "name": vm.OWNER if level == "boss" else "", "score": score}
    def identify(self, a): return dict(self.r)
class FakeLink:
    def __init__(self): self.sent = []
    def send(self, m): self.sent.append(m); return True

def mk(playing=True, level="stranger", score=0.3, iv=None, speak_end=0.0):
    c = vm.Core.__new__(vm.Core)
    c.player, c.spk, c.link = FakePlayer(playing), FakeSpk(level, score), FakeLink()
    c.iv, c.speak_end, c.spoken, c.ubuf, c.tts, c.cue_id, c.drop = iv, speak_end, "好的，我查了一下，量化组长今天上午在跑因子回测，所以下午整理了结果。", [], None, None, set()
    c.uis, c.ivq, c.backlog, c.enrolling = [], [], [], False
    c.ui = lambda k, p: c.uis.append((k, p))
    c._iv_mic = lambda t: c.ivq.append(t)
    c._iv_cancel = lambda *a: None
    c._preopen = lambda: None
    vm.utter_audio = lambda frames: None
    return c

ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("通过 " if cond else "失败 ") + name)

c = mk(); c.on_partial("所以")
check("普通模式出声中：短片段“所以”不打断", c.player.stopped == 0)
c = mk(); c.on_partial("等一下")
check("普通模式出声中：“等一下”立刻打断", c.player.stopped == 1)
c = mk(); c.on_partial("扬征三生无的")
check("普通模式出声中：4 字以上乱字仍算插话（打断）", c.player.stopped == 1)
c = mk(); c.on_final("扬征三生无的东西")
check("普通模式出声中：非老板声音的整句当回声丢掉、不发大脑", not c.link.sent and c.player.stopped == 0)
check("……并在窗口提示“没认出是你，这句没处理”", any(k == "status" and "没认出是你" in p for k, p in c.uis))
c = mk(level="boss", score=0.7); c.on_final("帮我查一下额度还剩多少")
check("普通模式出声中：老板声纹的整句打断并发给大脑", c.link.sent and c.player.stopped == 1)
c = mk(level="maybe", score=0.57); c.on_final("帮我查一下额度还剩多少")
check("普通模式出声中：声纹认不准（0.55–0.60）也照常发给大脑", c.link.sent)
c = mk(level="stranger", score=0.5); c.on_final("别说了别说了")
check("普通模式出声中：叫停的话即使声纹偏低也打断并发出", c.link.sent and c.player.stopped == 1)
c = mk(playing=False); c.player.last_audio = 0; c.on_final("你是谁呀")
check("普通模式没出声：陌生人的话照常发给大脑（权限由大脑按人处理）", c.link.sent)
# 面试模式
c = mk(playing=False, iv={"online": False}, speak_end=time.time() + 2); c.on_final("那你说一下")
check("面试模式（刚出完答案卡）：面试官（非老板）的整句照常交给面试逻辑", c.ivq == ["那你说一下"])
c = mk(playing=False, iv={"online": False}, speak_end=time.time() + 2); c.iv_partial = ""; c.on_partial("那你")
check("面试模式：面试官的短片段不被当回声，照常记下", getattr(c, "iv_partial", "") == "那你")
c = mk(playing=False, iv={"online": False}, speak_end=time.time() + 2)
check("面试模式：echo_window 恒为 False", c.echo_window() is False)
print("全部通过" if ok else "有失败"); sys.exit(0 if ok else 1)
