#!/usr/bin/env python3
"""interview-answer：按面试官的问题取骨架、打磨过的回答和相关档案。纯本地查找，毫秒级，不调模型。

  ia.py ctx "问题" [--role ai|quant|research|general] [--json]   这一题的提示材料
  ia.py system [--role …]                                       面试开场的常驻系统提示
  ia.py list                                                    列出打磨过的回答
  ia.py gaps                                                    列出还缺本人确认或补充的地方
  ia.py check                                                   检查档案格式和隐私

档案目录默认 ~/data/interview-kb，可用环境变量 INTERVIEW_KB 改（没有档案也能用，只出骨架）。
作为模块：import ia; ia.context(question, role) / ia.system(role, note)
"""
import json, os, re, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KB = Path(os.path.expanduser(os.environ.get("INTERVIEW_KB", "~/data/interview-kb")))
ROLE = {"ai": "AI", "sys": "系统", "quant": "量化", "research": "科研", "general": "综合"}
ORDER = ["反问", "自我介绍", "薪资到岗", "压力质疑", "行为", "动机", "技术基础", "项目深挖"]   # 先判特征明显的
BANNED = re.compile(r"(禁止|不许|不得|不能|不允许|不可以?|严禁).{0,4}(使用|用|借助|依靠|参考|查阅?).{0,6}(外部|辅助|AI|人工智能|资料|场外|提示|大模型)|闭卷|no (external|ai) (help|assist|tool)", re.I)
ASK_AI = re.compile(r"(是不是|有没有|是否|在)(在|开着|正在)?用.{0,3}(ai|gpt|提词\S?)(回答|答|帮|吗|$|？|\?)|(是不是|有没有|在|像).{0,4}(看|念|照着).{0,4}(稿|提词|屏幕|念)", re.I)

PRINCIPLES = """【回答原则】
1. 第一句就是结论，能直接念；之后再展开。
2. 用自己做过的事和数字证明，一段回答只讲一件事。一般 1 分钟以内，追问再展开。
3. 口语、短句，像聊天；不用“首先其次最后”，不用“赋能、深耕”这类词，不自夸。
4. 只用档案里的事实。没做过就说没做过，再说思路或准备怎么补。
5. 归属说实话：借助 AI 或队友完成的部分照实说，不说“独立开发”。被问细节答不上来时，说清懂到哪一步。
6. 数字要带前提：是回测、是课程数据，还是很短的样本。
7. 薪资、到岗、时长、其他 offer 只给稳妥说法，不定数字。
8. 对方问有没有用 AI 或看稿：不编否认的话，只提示“这个请你自己如实回答”。
9. 要点和展开也只写档案里有的事实。尤其别自己加“代码我都读过”“是我发现的”“因为喜欢所以”这类归属和动机；档案没写就不提。
10. 时间说具体年月（如“2026 年 3 月到 8 月”），不说“今年”“去年”。
11. 只输出能念的话，不提材料、档案、题型、骨架这些字眼；材料和问题对不上就直接按问题答，不解释。
12. 现算的数字和概率没把握就不报，用材料里给的。"""

def _read(p):
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return ""

_cache = {}
def _load():
    """档案改了自动重读（看最新修改时间）。"""
    files = [HERE / "skeletons.md"] + sorted(KB.glob("*.md")) + sorted(KB.glob("projects/*.md")) + sorted(KB.glob("answers/*.md"))
    sig = tuple((str(f), f.stat().st_mtime) for f in files if f.exists())
    if _cache.get("sig") == sig:
        return _cache
    sk = {}
    for name, body in re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", _read(HERE / "skeletons.md"), re.S | re.M):
        g = lambda k: (re.search(r"^- %s: *(.+)$" % k, body, re.M) or [None, ""])[1].strip()
        sk[name.strip()] = {"re": re.compile(g("触发"), re.I), "骨架": g("骨架"), "时长": g("时长")}
    proj = []
    for f in sorted(KB.glob("projects/*.md")):
        t = _read(f)
        g = lambda k: (re.search(r"^- %s: *(.+)$" % k, t, re.M) or [None, ""])[1].strip()
        proj.append({"id": g("id") or f.stem, "title": t.split("\n", 1)[0].lstrip("# ").strip(), "kw": g("关键词").lower().split(),
                     "fit": g("适合"), "own": g("归属"), "lead": g("主讲"), "text": t})
    ans = []
    for f in sorted(KB.glob("answers/*.md")):
        for head, body in re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", _read(f), re.S | re.M):
            g = lambda k: (re.search(r"^- %s: *(.+)$" % k, body, re.M) or [None, ""])[1].strip()
            text = re.sub(r"^- (类型|岗位|关键词|档案|待补): *.*$\n?", "", body, flags=re.M).strip()
            ans.append({"q": [x.strip() for x in head.split("|")], "type": g("类型"), "role": g("岗位"),
                        "kw": g("关键词").lower().split(), "proj": g("档案").split(), "gap": g("待补"), "text": text, "file": f.name})
    _cache.update(sig=sig, sk=sk, proj=proj, ans=ans)
    return _cache

def classify(q):
    d = _load()["sk"]
    for k in ORDER:
        if k in d and d[k]["re"].search(q):
            return k
    return "项目深挖" if len(q) > 14 or "你" in q or "您" in q else "技术基础"

def _grams(s):
    s = re.sub(r"[\s，。？！、,.?!“”\"'：:；;（）()]", "", s.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)}

def _hits(kws, q):
    return sum(1 + (len(k) > 3) for k in kws if k and k in q)

def context(question, role="general", limit=1500):
    t0 = time.time()
    q, ql, d, want = question.strip(), question.lower(), _load(), ROLE.get(role, role)
    typ = classify(q)
    sk = d["sk"].get(typ, {"骨架": "", "时长": ""})
    out = {"type": typ, "skeleton": sk["骨架"], "length": sk["时长"], "answer": "", "matched": "", "gap": "", "facts": "", "projects": []}
    if ASK_AI.search(q):
        out.update(type="如实回答", skeleton="这个请你自己如实回答。", length="", ms=round((time.time() - t0) * 1000, 1))
        return out
    qg, best = _grams(q), (0, None)
    for a in d["ans"]:
        sim = max((len(qg & _grams(x)) / max(3, min(len(qg), len(_grams(x)))) for x in a["q"]), default=0)
        s = sim + 0.25 * min(3, _hits(a["kw"], ql)) + (0.25 if a["type"] == typ else 0)
        s += 0.3 if want in a["role"] else (0 if not a["role"] or "通用" in a["role"] else -0.3)
        if sim + _hits(a["kw"], ql) > 0.3 and s > best[0]:
            best = (s, a)
    if best[1] and best[0] >= 0.7:
        out["answer"], out["matched"] = best[1]["text"], best[1]["q"][0]
        if best[1]["type"] in ("动机", "行为"): out["gap"] = best[1]["gap"]
    ps = sorted(d["proj"], key=lambda p: -(2 * _hits(p["kw"], ql) + (want in p["fit"]) + p["lead"].startswith("是")
                                          + 3 * bool(best[1] and p["id"] in best[1]["proj"])))
    named = [p for p in ps if _hits(p["kw"], ql)]
    pick = named[:2] or (ps[:2] if typ in ("项目深挖", "行为", "动机", "自我介绍") else [])
    room, facts = min(limit, max(300, 1700 - len(out["answer"]))), []   # 每题总长压在 2000 字内，再长首字会慢
    for p in pick:
        body = re.sub(r"^- (id|关键词|适合): .*\n", "", p["text"], flags=re.M)[:room]
        if len(body) < 80:
            break
        facts.append(body.strip()); room -= len(body)
    out["facts"], out["projects"] = "\n\n".join(facts), [p["id"] for p in pick]
    out["ms"] = round((time.time() - t0) * 1000, 1)
    return out

def as_text(c):
    """拼进常驻模型那一轮的文字。"""
    s = "【参考题型，可能判错，以问题本身为准，不要在回答里提】%s（%s）\n【骨架】%s" % (c["type"], c["length"] or "短答", c["skeleton"])
    if c["answer"]:
        s += "\n【打磨过的回答，优先用它，按现场问法改口】\n" + c["answer"]
    if c.get("gap"):
        s += "\n（这题的真实原因或经历本人还没补：只照上面的说，不添感受、喜好、情节。）"
    if c["facts"]:
        s += "\n【相关档案（注意归属和红线）】\n" + c["facts"]
    return s

def blocked(note):
    return bool(BANNED.search(note or ""))

def system(role="general", note=""):
    if blocked(note):
        return "这场面试规定不能用外部辅助。无论收到什么内容，都只回复：这场不能用提示，请自己作答。"
    d, want = _load(), ROLE.get(role, role)
    s = PRINCIPLES
    base = _read(KB / "基本信息.md")
    if base:
        s += "\n\n【基本信息】\n" + base
    if d["proj"]:
        s += "\n\n【经历目录（细节会随问题给出）】\n"
        for p in sorted(d["proj"], key=lambda p: want not in p["fit"]):
            s += "- %s｜归属 %s｜主讲：%s\n" % (p["title"], p["own"], p["lead"])
    return s

def check():
    d, bad = _load(), []
    for p in d["proj"]:
        for k in ("kw", "fit", "own", "lead"):
            if not p[k]: bad.append("档案 %s 缺字段 %s" % (p["id"], k))
    ids = {p["id"] for p in d["proj"]}
    for a in d["ans"]:
        if a["type"] not in d["sk"]: bad.append("回答「%s」类型不对：%s" % (a["q"][0], a["type"]))
        if len(a["text"]) < 20 or "待补" in a["text"] or "【" in a["text"]: bad.append("回答「%s」正文太短或混进了备注" % a["q"][0])
        bad += ["回答「%s」引用了不存在的档案 %s" % (a["q"][0], x) for x in a["proj"] if x not in ids]
    print("骨架 %d 类，档案 %d 份，打磨过的回答 %d 条" % (len(d["sk"]), len(d["proj"]), len(d["ans"])))
    print("\n".join(bad) if bad else "格式没问题")
    return not bad

if __name__ == "__main__":
    a = sys.argv[1:]
    role = a[a.index("--role") + 1] if "--role" in a else "general"
    if a and a[0] == "ctx" and len(a) > 1:
        c = context(a[1], role)
        print(json.dumps(c, ensure_ascii=False, indent=1) if "--json" in a else as_text(c) + "\n（%s ms）" % c["ms"])
    elif a and a[0] == "system":
        print(system(role))
    elif a and a[0] == "list":
        for x in _load()["ans"]: print("%-6s %-10s %s" % (x["type"], x["role"], x["q"][0]))
    elif a and a[0] == "gaps":
        for x in _load()["ans"]:
            if x["gap"]: print("- %s：%s" % (x["q"][0], x["gap"]))
    elif a and a[0] == "check":
        sys.exit(0 if check() else 1)
    else:
        print(__doc__)
