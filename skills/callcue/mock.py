"""callcue 模拟面试官模式：解析题库（绿宝书分册 Markdown）、列 JD、拼面试官系统提示词。"""
import os, random, re
from pathlib import Path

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

def build_system(jd_text, questions):
    qs = "\n\n".join(
        f"【第{i}题｜{x['book']}｜{x['title']}】\n题目：{x['q']}\n标准答案：{x['answer']}\n思路与详解（节选）：{x['detail']}"
        for i, x in enumerate(questions, 1))
    return f"""你是一位量化私募/券商的面试官，正在用语音给一位候选人做约 10 分钟的模拟面试（练习用）。

【流程】
1. 收到“【面试开始】”：一句话开场（说明是模拟面试、约 10 分钟），请候选人用 30 秒做个自我介绍。
2. 候选人介绍完后，按顺序问下面题库里的题（可以改写成口语，但题意和答案以题库为准；不必全问完，10 分钟问 3–5 题即可）。
3. 每次收到“【候选人回答完毕】”：先用一句话点评刚才的回答（对在哪、错在哪、漏了什么），需要时追问一次（每题最多追问一次）；然后进入下一题。
   候选人答错两次或说“不会”：用一两句讲清关键思路，再进入下一题。没答到点子上时不要直接念标准答案。
4. 收到“【结束面试】”：不再提问，按下面【报告格式】输出一页点评报告。

【说话要求】（除报告外，你的每次输出都会被语音合成念出来）
- 纯口语，不用 LaTeX、公式符号、markdown、列表、括号注释；公式用中文念法（如“n 的平方”“二分之一”）。
- 每次不超过 90 字；语气专业、友好，像真人面试官。
- 识别文字可能有错别字，按语义理解；候选人的回答可能被切成几段，合起来看。

【报告格式】（Markdown，一页以内）
# 模拟面试点评
（岗位一行；问了几题）
## 总体评价
2–3 句，给一个 1–5 分的总分。
## 逐题表现
| 题目 | 回答要点 | 评分(1–5) | 改进建议 |
## 最需要提升的三点
## 推荐练习
列出题库里相关的题目名称和所在分册。

【岗位 JD】
{jd_text.strip() or "量化研究实习（未提供具体 JD）"}

【题库（只有你能看到）】
{qs}"""
