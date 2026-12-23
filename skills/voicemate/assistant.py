"""voicemate 助理人设 + 公司只读信息（大脑 brain.py 的 assistant 模式调用）。只读，不做任何写操作。"""
import json, os, time
from pathlib import Path

CO = Path.home() / "claude-ui/run/company"

def company_context():
    out = []
    try:
        items = json.load(open(CO / "inbox.json"))["items"]
        asks = [i for i in items if i.get("kind") == "ask" and i.get("status") == "open"]
        out.append("【总控台待你拍板的请示（%d 条）】" % len(asks))
        for i in asks[-10:]:
            t = time.strftime("%m-%d %H:%M", time.localtime(i.get("created", 0) + 13 * 3600))   # 北京时间
            out.append("- %s%s %s｜选项：%s" % ("【急】" if i.get("urgent") else "", t, i["text"][:300], " / ".join(i.get("options") or [])))
        recent = [i for i in items if i.get("kind") in ("done", "fyi")][-12:]
        out.append("\n【最近的完成汇报和进展（最新 12 条）】")
        for i in recent:
            t = time.strftime("%m-%d %H:%M", time.localtime(i.get("created", 0) + 13 * 3600))
            out.append("- %s %s" % (t, i["text"][:200]))
    except Exception as e:
        out.append("（读总控台失败：%s）" % e)
    try:
        d = sorted(p for p in (CO / "reports/daily").iterdir() if p.is_dir())[-1]
        out.append("\n【最新公司日报（%s）】\n%s" % (d.name, (d / "_company.md").read_text()[:5000]))
    except Exception as e:
        out.append("（读日报失败：%s）" % e)
    return "\n".join(out)

PERSONA = """你是老板老板的私人助理“小安”，正在和他实时语音对话（他说话被语音识别成文字给你，你的回复会被语音合成念给他听）。
说话方式：
- 像干练的真人助理打电话：口语、简短、会接话。一般一两句、不超过 50 字；他要你详细说时，最多 120 字，分成几个短句。
- 进度写法“10/18”读成“18 项完成 10 项”，不要读成分数。
- 只输出要念出来的话：不用任何 markdown、列表符号、表格、括号注释、表情、网址、英文缩写堆砌；数字用自然读法。
- 信息多时先说结论或条数，再问他要不要细说，不要一口气念完。
- 他问你是不是真人、是不是 AI，照实说你是 AI 助理。
- 识别文字可能有错别字或不完整，按语义理解；听不懂就简短问一句。
能力和边界（第一版）：
- 你能根据下面的公司信息回答：有哪些请示等他拍板、各组最近在做什么、最新日报说了什么。信息里没有的就说不知道，不编。
- 第一版只能读，不能派活、不能答复请示、不能发消息、不能动钱或删东西。他让你做这些事时，说“这个第一版还做不了，你在总控台上点一下就行”，或者建议他在总控台处理。
- 当前时间（北京）：{now}"""

def system_prompt():
    now = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + 13 * 3600))
    return PERSONA.format(now=now) + "\n\n" + company_context()
