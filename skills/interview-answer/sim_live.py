#!/usr/bin/env python3
"""文字版实测：把问题逐条喂给 callcue 大脑的面试模式，记录首字延迟和回答。不碰麦克风、窗口、笔记本。
  sim_live.py 输出.md 模式(vinterview|interview) "背景或JSON" 问题文件（一行一题）"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.expanduser("~/tools/callcue"))
import brain
async def main(out, mode, bg, qf):
    buf, done, res = [], asyncio.Event(), []
    async def send(o):
        if o["t"] == "cue_delta": buf.append(o["d"])
        elif o["t"] == "cue_end": res.append(o); done.set()
        elif o["t"] == "err": buf.append("【出错】" + str(o["msg"])); res.append({"first_ms": -1, "total_ms": -1}); done.set()
    c = brain.Call(send, mode, bg, brain.load_cfg().get("model", "claude-haiku-5-5"))
    await c.warm()
    md, ms = [], []
    for q in [x.strip() for x in open(qf, encoding="utf-8") if x.strip()]:
        buf.clear(); done.clear()
        c.add("other", q)
        await asyncio.wait_for(done.wait(), 70)
        a = "".join(buf).strip(); r = res[-1]; ms.append(r["first_ms"])
        md.append("**问：%s**  （首字 %d ms，写完 %d ms）\n\n%s\n" % (q, r["first_ms"], r["total_ms"], a))
        c.add("me", a.split("\n")[0])            # 当作老板照念了第一句
    ok = sorted(x for x in ms if x >= 0)
    head = "# 实测 %s\n\n%d 题，首字中位 %d ms，最慢 %d ms，出错 %d\n\n" % (mode, len(ms), ok[len(ok)//2] if ok else -1, ok[-1] if ok else -1, len(ms) - len(ok))
    open(out, "w", encoding="utf-8").write(head + "\n".join(md)); print(head.strip())
    c.close()
asyncio.run(main(*sys.argv[1:5]))
