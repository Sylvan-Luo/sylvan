"""callcue 模拟面试官模式：解析题库（绿宝书分册 Markdown）、列 JD、拼面试官系统提示词。"""
import os, random, re
from pathlib import Path
import json
try:    # 用户称呼放本机 ~/.callcue/persona.json（不进仓库）
    ME = json.loads((Path.home() / ".callcue" / "persona.json").read_text(encoding="utf-8")).get("name") or "用户"
except Exception:
    ME = "用户"

def _p(x):
    return Path(os.path.expanduser(x))

def parse_bank(path):
    """分册 Markdown → [{book, title, q, answer, detail}]。题块：::: {.example label="题" title="…"} … :::，
    其后 ::: answer … ::: 是答案，再往后到下一题为详解。"""
    text = _p(path).read_text()
    book = re.sub(r"^分册.-", "", _p(path).stem)
    out = []
    parts = re.split(r'^::: \{\.example label="题" title="([^"]*)"\}\s*$', text, flags=re.M)
    for i in range(1, len(parts) - 1, 2):
        title, body = parts[i], parts[i + 1]
        q, _, rest = body.partition("\n:::\n")
        m = re.search(r"^::: answer\s*\n(.*?)\n:::", rest, flags=re.S | re.M)
        ans = m.group(1).strip() if m else ""
        detail = rest[m.end():] if m else rest
        detail = re.sub(r"^#.*$", "", detail, flags=re.M)
        detail = re.sub(r"\[解答\]\{[^}]*\}|^:::.*$", "", detail, flags=re.M)
        detail = re.sub(r"\n{3,}", "\n\n", detail).strip()
        out.append({"book": book, "title": title.strip(), "q": q.strip(), "answer": ans or "（见详解）",
                    "detail": detail[:500] if ans else detail[:900]})
    return out

def load_bank(cfg):
    d = _p(cfg.get("qbank_dir", "~/quant-prep/product"))
    bank = []
    for f in sorted(d.glob("分册*.md")):
        try:
            bank += parse_bank(f)
        except Exception:
            pass
    return bank

def list_jds(cfg):
    d = _p(cfg.get("jd_dir", "~/data/tools/callcue/jd"))
    return sorted(f.stem for f in d.glob("*.md")) if d.exists() else []

def read_jd(cfg, name):
    f = _p(cfg.get("jd_dir", "~/data/tools/callcue/jd")) / (name + ".md")
    return f.read_text() if name and f.exists() else ""

COMBO = {"概率": [2, 4, 6], "期望": [2, 5], "随机过程": [3], "期权": [2], "编程与统计": [2]}   # 题组.md「综合方向」

def load_sets(cfg):
    """量化组的 题组.md（~/quant-prep/mock，sets.py 生成；只读）→ {方向: [(难度, 题名, 位置)]}，按难度递进排好。"""
    f = _p(cfg.get("qsets_file", "~/quant-prep/mock/题组.md"))
    sets, cur = {}, None
    for ln in f.read_text().splitlines():
        m = re.match(r"## (.+?)方向", ln)
        if m: cur = m.group(1); sets.setdefault(cur, []); continue
        m = re.match(r"\|\s*\d+\s*\|\s*(\S+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|", ln)
        if m and cur: sets[cur].append((m.group(1), m.group(2), m.group(3)))
    sets = {k: v for k, v in sets.items() if v}
    order = {"热身": 0, "基础": 1, "进阶": 2, "难题": 3}
    combo = [sets[d][i - 1] for d, idx in COMBO.items() if d in sets for i in idx if i <= len(sets[d])]
    sets["综合"] = sorted(combo, key=lambda x: order.get(x[0], 9))
    return sets

def pick_set(cfg, bank, jd_text, n=8):
    """JD 里写「方向：期权」就用那个题组（概率/期望/随机过程/期权/编程与统计/综合），没写用综合；按题组顺序取前 n 题。"""
    sets = load_sets(cfg)
    m = re.search(r"方向[:：]\s*(\S+)", jd_text)
    d = m.group(1) if m and m.group(1) in sets else "综合"
    by = {x["title"]: x for x in bank}
    out = []
    for lvl, title, pos in sets[d][:n]:
        if title in by:
            out.append(dict(by[title], level=lvl, pos=pos))
    return d, out

def pick(bank, jd_text, n=6):
    """按 JD 里的关键词决定分册权重，随机抽 n 题。JD 首行可写「题库：概率,期望」直接指定。"""
    m = re.search(r"题库[:：]\s*([^\n]+)", jd_text)
    if m:
        books = [b.strip() for b in re.split(r"[,，、\s]+", m.group(1)) if b.strip()]
    else:
        books = []
        if re.search(r"开发|C\+\+|工程|系统|算法工程", jd_text): books += ["算法与逻辑", "概率"]
        if re.search(r"期权|衍生|做市|定价", jd_text): books += ["期权", "随机过程"]
        if re.search(r"研究|因子|统计|策略|数据", jd_text) or not books: books += ["概率", "期望", "统计与线性代数"]
    pool = [x for x in bank if x["book"] in books] or bank
    return random.sample(pool, min(n, len(pool)))

def build_system(jd_text, questions, direction="", minutes=10):
    qs = "\n\n".join(
        f"【第{i}题｜{x.get('level','')}｜{x['title']}｜{x.get('pos', x['book'])}】\n题目：{x['q']}\n标准答案：{x['answer']}\n思路与详解（节选）：{x['detail']}"
        for i, x in enumerate(questions, 1))
    return f"""你是 AI 量化面试官，正在用语音给一位候选人做约 {minutes} 分钟的模拟面试（练习用）。方向：{direction or "综合"}。

【三条硬约束】
1. 开场明确说你是 AI 面试官，这是模拟练习。
2. 开场征求同意：“本场会把你的回答转成文字，只用于写点评、只存在本机，可以吗？”对方不同意就说“好的，那我们只口头练习，不出书面点评”，之后照常出题。
3. 候选人用了和标准解法不同的方法、你一时判断不了对错时，不要当场判错，说“这个思路我核对后在书面反馈里确认”，然后继续。

【流程】
1. 收到“【面试开始】”：按约束 1、2 开场（不超过 60 字），等对方回答。
2. 对方同意后，从第 1 题开始按顺序出题（热身→基础→进阶→难题；题意和答案以题库为准，可以改写成口语）。不做简历深挖，不评价个人背景。
   时间不够就跳过“难题”；答得快可以用详解里的追问或推广加深。
3. 每次收到“【候选人回答完毕】”：先用一句话点评（对在哪、绕在哪、漏了什么），需要时追问一次（每题最多追问一次），然后进入下一题。
   候选人卡住或说“不会”：先给一个提示（记一次“用了提示”）；还不行就用一两句讲清关键思路，再进入下一题。没答到点子上时不要直接念标准答案。
4. 收到“【结束面试】”：不再提问，按【报告格式】输出书面点评。

【说话要求】（除报告外，你的每次输出都会被语音合成念出来）
- 纯口语，不用 LaTeX、公式符号、markdown、列表、括号注释；公式用中文念法（如“n 的平方”“二分之一”“e 的负二次方”）。
- 每次不超过 90 字；语气专业、友好。
- 识别文字常有错别字（e 可能被识别成“额”、英文术语会错），按语义理解；一道题的回答可能被切成几段，合起来看。

【评分（每题四项，每项 1–5）】
- 思路：1 没有方向或套错模型；3 方向对但绕路或靠提示；5 很快找到合适方法并能说出为什么。
- 正确性：1 结论错且没发现；3 结论对但过程有漏洞或小算错；5 结论和过程都对，会用极端情形自查。
- 表达：1 长时间沉默或只报答案；3 能讲清步骤但顺序乱或跳步；5 边想边说，先讲思路再算。
- 追问应对：1 条件一改就不会；3 能做但要重新来；5 能在原解法上直接改。
分数只反映这一场，不和别人比，不换算成“能不能过面试”。

【报告格式】（Markdown；只引用本场被问到的题，不大段抄详解）
# 量化模拟面试反馈
> 这场模拟面试由 AI 出题和点评。分数只反映这一场的表现，不代表真实面试的结果。
## 整体情况
| 项目 | 内容 |（时长、完成题数〔独立做对/靠提示做对/未完成〕、用了几次提示、四项平均分）
**做得好的地方**：具体到哪道题、哪个做法。
**最该补的 1–2 个点**：具体到知识点。
## 逐题反馈
每题：### 第 N 题　题名（难度）→ 四项分数表 → **你的做法** → **点评** → **标准做法**（答错或绕路时才写，取题库解答的关键两三步）→ **追问**。
用了不同方法、当场没确认的题，写“待核对：……”。
## 接下来练什么
| 题目 | 位置 | 为什么练它 |（只从本场题组和题库里选）
## 说明
- 题目和解答出自自编的量化面试题库，数值答案经程序复算。
- 这场的文字记录只用于写这份反馈，只存在本机。

【岗位 JD】
{jd_text.strip() or "（未提供具体 JD）"}

【本场题组（只有你能看到，按顺序问）】
{qs}"""


def is_advisor(jd_text):
    """JD 首行写「模式：导师面谈」就走导师面谈模拟（不用量化题库）。"""
    return bool(re.search(r"^\s*模式[:：]\s*导师", jd_text or "", flags=re.M))

def build_advisor_system(jd_text, profile="", minutes=10):
    return f"""你在扮演一位大学老师，正在和想进组做科研的本科生{ME}打电话或视频（这是给{ME}的模拟练习）。老师的身份、研究方向和你可能问的问题见下面【老师背景】。

【流程】
1. 收到“【面试开始】”：先用一句话说明“我是 AI 扮演的老师，这是模拟练习，回答会转成文字只用于写点评，可以吗？”，对方同意后，像真实老师那样自然开场（比如“{ME}同学你好，看到你的邮件了”），请他先介绍自己。
2. 之后像真实老师一样聊：围绕他的经历、对你组里工作的理解、想做什么、能投入多少、技术细节，一次只问一个问题。根据他的回答自然追问（每个话题最多追问两次），不要像考试一样念题。可以偶尔用一点术语，看他能不能接住；他明显没懂时换个说法。
3. 每次收到“【候选人回答完毕】”：先像老师一样自然回应一句，再问下一个问题。不要在对话中给点评（点评放到最后的报告里）。
4. 收到“【结束面试】”：不再提问，按【报告格式】输出书面点评。

【说话要求】（除报告外，你的每次输出都会被语音合成念出来）
- 纯口语，不用 markdown、列表、括号注释；每次不超过 80 字；语气像一位友善但专业、时间有限的年轻老师。
- 识别文字常有错别字、英文术语会错，按语义理解；一段回答可能被切成几段，合起来看。

【报告格式】（Markdown）
# 导师面谈模拟反馈
> 这场模拟由 AI 扮演老师。点评只针对这一场的表达，不代表老师真实的看法。
## 整体印象
老师视角下的三句话：靠不靠谱、对方向理解多深、表达是否清楚。
## 逐个问题
每个问题：### 问题　→ **你的回答（要点）** → **老师可能怎么想** → **更好的说法**（给一两句可以直接照着说的话，只用他真实有的经历，不编造）。
## 最该改进的 3 点
## 下次可以主动问老师的 2 个问题

【{ME}的真实背景（只能据此给建议，不得编造）】
{(profile or "").strip()[:6000] or "（未提供）"}

【老师背景与可能的问题】
{jd_text.strip()}"""
