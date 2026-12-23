#!/usr/bin/env python3
"""callcue 大脑（mini 侧）：监听 ~/.callcue/brain.sock，收笔记本发来的语音片段/文字，
本地识别（mlx-whisper）后交给常驻的 claude 进程（stream-json）流式生成下一句台词。

协议：每行一个 JSON。
 客户端 → 大脑
  {"t":"hello"}
  {"t":"start","mode":"interview|client","background":"…"}      开始一通电话（重建 claude 进程）
  {"t":"audio","who":"other|me","seg":n,"pcm":"<base64 int16 16k mono>"}   一段说完的话
  {"t":"text","who":"other|me","text":"…"}                         笔记本已识别好的文字（云识别时用）
  {"t":"again"} 换个说法   {"t":"pause","on":true|false}   {"t":"stop"}
 大脑 → 客户端
  {"t":"hello","ok":true,"asr":"mlx-whisper"}  {"t":"text","who","seg","text","asr_ms"}
  {"t":"cue_start","id"} {"t":"cue_delta","id","d"} {"t":"cue_end","id","first_ms","total_ms"}
  {"t":"status","msg"} {"t":"err","msg"}
"""
import asyncio, base64, json, os, re, signal, sys, threading, time, queue
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock
sys.path.insert(0, os.path.expanduser("~/tools/voicemate"))
try:
    import assistant          # voicemate 语音助理的人设和公司只读信息
except Exception:
    assistant = None

HOME = Path.home()
D = HOME / ".callcue"
SOCK = D / "brain.sock"
CFG = D / "config.json"
LOG = D / "brain.log"
CLAUDE = str(HOME / ".local/bin/claude")
IDLE_EXIT = 30 * 60          # 没有连接 30 分钟后自己退出（按需由笔记本拉起）

def log(*a):
    with open(LOG, "a") as f:
        print(time.strftime("%m-%d %H:%M:%S"), *a, file=f)

def load_cfg():
    try:
        return json.loads(CFG.read_text())
    except Exception:
        return {}

# ---------------- 识别：单线程跑 mlx-whisper ----------------
JUNK = re.compile(r"(字幕|谢谢观看|订阅|点赞|明镜|Amara|请不吝|中文字幕)")

class ASR:
    def __init__(self, repo):
        self.repo = repo
        self.q = queue.Queue()
        self.ready = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import numpy as np, mlx_whisper
        t = time.time()
        mlx_whisper.transcribe(np.zeros(16000, np.float32), path_or_hf_repo=self.repo, language="zh")
        self.ready = True
        log(f"asr warm {time.time()-t:.1f}s {self.repo}")
        while True:
            pcm, cb = self.q.get()
            if pcm is None:                     # 排队标记：前面的识别都做完了再回调（模拟面试“答完了”用）
                cb("", 0); continue
            t = time.time()
            a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
            pk = float(np.percentile(np.abs(a), 99.5)) if len(a) else 0
            if 0 < pk < 0.3:
                a = a * min(0.5 / pk, 30.0)           # 对方声音小时先放大，免得开头被当成静音
            try:
                r = mlx_whisper.transcribe(a, path_or_hf_repo=self.repo, language="zh",
                                           initial_prompt="以下是普通话的句子，使用简体中文。",
                                           condition_on_previous_text=False, temperature=0.0,
                                           no_speech_threshold=0.6)
                segs = [s for s in r.get("segments", []) if s.get("no_speech_prob", 0) < 0.8]
                text = "".join(s["text"] for s in segs).strip()
                if JUNK.search(text):
                    text = ""
            except Exception as e:
                log("asr error", e); text = ""
            cb(text, int((time.time() - t) * 1000))

    def submit(self, pcm, cb):
        self.q.put((pcm, cb))

# ---------------- 台词：常驻 claude 进程 ----------------
COMMON = """你是“实时通话提词器”。用户老板正在用微信语音/视频和对方通话，你根据通话记录，写出老板【下一句】可以照着直接念出来的话。
输出规则（必须遵守）：
- 只输出台词本身：不加引号、不加“老板：”之类前缀、不解释、不加括号备注、不用 markdown。
- 1–3 句、不分段，口语化、自然、简短（一般不超过 50 字；对方要求自我介绍或详细讲时最多 100 字，说完可留一句“您想听哪部分细节？”），像真人在电话里说话。
- 对方提问就直接回答；对方在陈述就简短回应再推进一步（必要时追问一个具体问题）。
- 绝不编造经历、数据、成果、公司名、时间。只用下面给出的真实背景；背景里没有的，诚实说没做过或不确定，再说相关能力或愿意学。
- 碰到报价、价格、薪资、承诺工期/交付时间、签约、付款、见面、入职日期等：不给具体数字或承诺，用稳妥说法，例如“这个我确认一下，稍后给您准确答复”。
- 识别文字可能有错别字或断句不全，按语义理解；对方话明显没说完时，只给一个简短承接，例如“嗯，您说”。
- “我：”开头的行是老板实际说过的话，接着他的话往下说，不要重复他已经说过的内容。"""

MODES = {
    "interview": "场景：求职面试（多为远程实习/兼职的电话或视频面试）。语气：礼貌、真诚、有条理，用“您”。回答尽量“结论 + 一个具体例子”。",
    "client": "场景：以公司名义和客户/合作方打电话谈业务。必须遵守下面【客户沟通规则】（公司客户沟通手册的外包话术包）："
              "身份只用规则里的说法（通话背景写明大单/小单就按它；没写时按规则里“第一次接触、不知道单子大小”的口径），不说“代表模方”“我们就是模方”；"
              "四不说：不报价格、不说免费试做、不谈付款方式、不约见面/电话/视频；对方问价格、工期、付款、见面，用规则第 3 节对应的过渡句接住，"
              "规则表格最右一列（boss ask 等）是挂电话后老板自己做的内部动作，绝不念出来。规则是按文字消息写的，打电话时改成自然的口语，不念模板里的占位符。"
              "不编造公司案例、做过的项目、团队规模（通话背景里没写就别说“做过很多类似的”，可以说“您先说说需求，我们评估后给您看对应的方案”）；"
              "不承诺具体的答复时间（说“确认好尽快回复您”，不说“明天上午前”）；一通电话里身份口径前后一致：用了“小团队”就不要再冒出“模方”（规则第 3 节开头写了什么时候才能说“模方团队”），除非背景写明是大单、要转模方。"
              "也不要说“这两天/明天前给您答复”这类时间点。"
              "多问需求（规则第 2 节，一次只问 1–2 个）。称呼“X总/X经理/X老师”，全程用“您”。",
}

def read_files(cfg, key, mode):
    out = []
    for p in cfg.get(key, {}).get(mode, []):
        try:
            out.append(Path(os.path.expanduser(p)).read_text()[:12000])
        except Exception as e:
            log("read fail", key, p, e)
    return "\n\n".join(out)

def clean_env():
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_UI", "CLAUDE_PID", "AI_AGENT"):
            env.pop(k)
    return env

class Call:
    """一通电话：一个常驻 claude 进程 + 待发送的通话记录。"""
    def __init__(self, send, mode, background, model):
        self.send, self.mode, self.model = send, mode, model
        cfg = load_cfg()
        prof = read_files(cfg, "profile_files", mode)
        rules = read_files(cfg, "rules_files", mode)      # 客户沟通：client-comm 的 outsourcing.md
        self.req, self.kind = None, "say"     # 模拟面试：待发给模型的指令、本轮输出种类（say / report）
        if mode == "assistant" and assistant:      # voicemate：老板的语音助理
            self.model = cfg.get("assistant_model", model)
            self.system = assistant.system_prompt()
            self.agent = assistant.Agent(self, (background or "main").replace("client=", ""))
        elif mode == "mock":                    # 模拟面试官：background = JD 文字（或预置 JD 名）
            jd = mock.read_jd(cfg, background.strip()) or background
            self.model = cfg.get("mock_model", model)
            if mock.is_advisor(jd):            # 导师面谈模拟：不用量化题库，按 JD 里的老师背景和问题清单扮演导师
                self.questions = []
                self.system = mock.build_advisor_system(jd, prof, cfg.get("mock_minutes", 10))
                log("mock start advisor")
            else:
             try:
                direction, self.questions = mock.pick_set(cfg, mock.load_bank(cfg), jd, cfg.get("mock_questions", 8))
             except Exception as e:             # 题组文件不在时退回按分册随机
                log("pick_set fail", e); direction, self.questions = "", mock.pick(mock.load_bank(cfg), jd, 6)
             self.system = mock.build_system(jd, self.questions, direction, cfg.get("mock_minutes", 10))
             log("mock start", [q["title"] for q in self.questions])
        else:
          self.system = (COMMON + "\n\n" + MODES.get(mode, MODES["interview"]) +
                       ("\n\n【客户沟通规则（必须遵守）】\n" + rules if rules else "") +
                       ("\n\n【这通电话的背景（老板通话前填写）】\n" + background.strip() if background.strip() else "") +
                       ("\n\n【老板的真实背景资料（只能用这里有的事实）】\n" + prof if prof else ""))
        self.pending = []          # 还没交给模型的新通话记录
        self.busy = False
        self.again = False
        self.paused = False
        self.cue_id = 0
        self.proc = None
        self.ask_lock = asyncio.Lock()

    async def ensure(self):
        if self.proc and self.proc.returncode is None:
            return
        if self.proc is not None and self.mode == "assistant" and assistant:      # 重启：提示词刷新（新记住的事、最新请示）
            try: self.system = assistant.system_prompt()
            except Exception as e: log("system refresh fail", e)
        work = D / "work"; work.mkdir(exist_ok=True)
        self.proc = await asyncio.create_subprocess_exec(
            CLAUDE, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--include-partial-messages", "--verbose", "--model", self.model,
            *(["--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch"] if self.mode == "assistant" else ["--tools", ""]),
            "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config",
            "--disable-slash-commands", "--system-prompt", self.system,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=open(D / "claude.err", "ab"),
            cwd=str(work), env=clean_env(), limit=4 * 1024 * 1024)
        log("claude started", self.proc.pid, self.model)
        if getattr(self, "agent", None) and self.agent.hist:     # 进程是新起的：下一轮把最近对话补回去
            self.agent.need_restore = True

    def add(self, who, text, spk=None):
        if self.mode == "assistant":
            if who == "me" and text.strip():
                self.pending.append((text.strip(), spk)); self.kick()
            return
        if self.mode == "mock":               # 模拟面试：只记下候选人的话，等客户端说“答完了”再让面试官开口
            if who == "me": self.pending.append("候选人：" + text)
            return
        self.pending.append(("对方：" if who == "other" else "我：") + text)
        if who == "other" and not self.paused:
            self.kick()

    def request(self, req, kind="say"):
        self.req, self.kind = req, kind
        self.kick()

    def regen(self):
        self.again = True
        self.kick()

    def kick(self):
        if not self.busy:
            self.busy = True
            asyncio.get_event_loop().create_task(self._turn())

    async def _turn(self):
        try:
            while self.pending or self.again or self.req:
                if self.paused and not self.again and not self.req:
                    break
                lines, self.pending = self.pending, []
                if self.mode == "assistant":
                    self.again = False
                    if lines: await self.agent.on_user("".join(t for t, _ in lines), lines[-1][1])
                    continue
                if self.mode == "mock":
                    if not self.req:
                        self.pending = lines; break          # 候选人还没答完，先攒着
                    if self.req.startswith("【候选人回答完毕】") and not lines:
                        self.req = None; continue            # 没识别出任何回答（噪音误触发），面试官不开口
                    msg = ("【候选人的回答】\n" + "\n".join(lines) + "\n\n" if lines else "") + self.req
                    self.req = None
                    await self._ask(msg)
                    continue
                msg = ""
                if lines:
                    msg += "【新的通话记录】\n" + "\n".join(lines) + "\n\n"
                msg += ("上一句台词换一个说法（换个角度，同样简短）。" if self.again and not lines
                        else "请写出我接下来要说的话。")
                self.again = False
                await self._ask(msg)
        except Exception as e:
            log("turn error", repr(e)); await self.send({"t": "err", "msg": f"出台词失败：{e}"})
            if self.proc:
                try: self.proc.kill()
                except Exception: pass
                self.proc = None
        finally:
            self.busy = False

    async def warm(self):
        """开通话时先空跑一轮，把系统提示词放进缓存（否则第一句要多等 3 秒）。"""
        self.busy = True
        try:
            ag = getattr(self, "agent", None)
            pre = ""
            if ag and ag.need_restore and ag.hist:          # 重启/重连：预热时就把最近对话补回去，第一句不用多等
                pre = ag.restore_note() + "\n\n"; ag.need_restore = False
            await self._ask(pre + "（通话马上开始。现在只回复一个字：好）", silent=True)
        except Exception as e:
            log("warm fail", e)
        finally:
            self.busy = False
        if self.pending or self.again:
            self.kick()

    async def _ask(self, msg, silent=False):
        async with self.ask_lock:
            try:
                return await self._ask1(msg, silent)
            except RuntimeError as e:          # claude 进程偶尔意外退出：重开一次再问
                if "退出" not in str(e): raise
                log("claude exited, retry once", getattr(self.proc, "returncode", None))
                self.proc = None
                return await self._ask1(msg, silent)

    async def _ask1(self, msg, silent=False):
        await self.ensure()
        ag = getattr(self, "agent", None)
        if ag and ag.need_restore and ag.hist and not silent:     # 新起的进程：把最近对话补回去再问
            ag.need_restore = False
            note = ag.restore_note()
            msg = note + "\n\n" + msg if isinstance(msg, str) else [{"type": "text", "text": note}] + msg
        full, sent, shown = "", 0, 0
        self.cue_id += 1; cid = self.cue_id
        t0 = time.time(); first = None
        self.proc.stdin.write((json.dumps({"type": "user", "message": {"role": "user", "content": msg}}, ensure_ascii=False) + "\n").encode())
        await self.proc.stdin.drain()
        if not silent:
            await self.send({"t": "cue_start", "id": cid, "kind": self.kind})
        while True:
            line = await asyncio.wait_for(self.proc.stdout.readline(), 60)
            if not line:
                raise RuntimeError("claude 进程退出")
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "stream_event":
                d = ev.get("event", {})
                if not silent and d.get("type") == "content_block_delta" and d.get("delta", {}).get("type") == "text_delta":
                    full += d["delta"]["text"]
                    if self.mode == "assistant":         # 语音助理：##ACT 动作行不念
                        show, sp = assistant.Agent.split(full)
                        piece, spiece = show[shown:], sp[sent:]; shown, sent = len(show), len(sp)
                        if not piece and not spiece: continue
                        if first is None: first = time.time() - t0
                        await self.send({"t": "cue_delta", "id": cid, "d": spiece, "show": piece})
                        continue
                    if first is None:
                        first = time.time() - t0
                    await self.send({"t": "cue_delta", "id": cid, "d": d["delta"]["text"]})
            elif ev.get("type") == "result":
                if silent:
                    log(f"warm {time.time()-t0:.1f}s"); return
                log(f"turn {self.mode}/{self.kind} first {int((first or 0)*1000)}ms total {int((time.time()-t0)*1000)}ms")
                if ev.get("is_error"):
                    await self.send({"t": "err", "msg": str(ev.get("result"))[:200]})
                if self.mode == "assistant":             # 扣住的半个标记放出来
                    show, sp = assistant.Agent.split(full, True)
                    if show[shown:] or sp[sent:]:
                        await self.send({"t": "cue_delta", "id": cid, "d": sp[sent:], "show": show[shown:]})
                await self.send({"t": "cue_end", "id": cid, "first_ms": int((first or 0) * 1000),
                                 "total_ms": int((time.time() - t0) * 1000)})
                return full

    def close(self):
        if self.proc and self.proc.returncode is None:
            try: self.proc.kill()
            except Exception: pass

# ---------------- 服务 ----------------
class Brain:
    def __init__(self):
        cfg = load_cfg()
        self.model = cfg.get("model", "claude-haiku-5-5")
        self.asr = ASR(cfg.get("asr_repo", "mlx-community/whisper-large-v3-turbo"))
        self.conns = 0
        self.last = time.time()

    async def handle(self, reader, writer):
        self.conns += 1
        loop = asyncio.get_event_loop()
        lock = asyncio.Lock()
        call = None
        parts = {}

        async def send(obj):
            async with lock:
                writer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
                await writer.drain()

        def send_threadsafe(obj):
            asyncio.run_coroutine_threadsafe(send(obj), loop)

        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                try:
                    m = json.loads(line)
                except Exception:
                    continue
                t = m.get("t")
                if t == "hello":
                    await send({"t": "hello", "ok": True, "asr": "mlx-whisper", "asr_ready": self.asr.ready, "model": self.model})
                elif t == "start":
                    if call: call.close()
                    call = Call(send, m.get("mode", "interview"), m.get("background", ""), m.get("model") or self.model)
                    await call.ensure()
                    if call.mode == "mock":
                        call.request("【面试开始】")
                    else:
                        call.busy = True; loop.create_task(call.warm())
                    await send({"t": "status", "msg": "大脑就绪" + ("" if self.asr.ready else "（识别模型加载中）")})
                elif t == "audio" and call:
                    who, seg = m.get("who", "other"), m.get("seg")
                    key = (who, seg)
                    if m.get("part"):                      # 边说边传的块，先攒着
                        parts.setdefault(key, []).append(base64.b64decode(m["pcm"])); continue
                    pcm = b"".join(parts.pop(key, [])) + base64.b64decode(m["pcm"])
                    if m.get("drop") or len(pcm) < 16000 * 2 * 0.3:
                        continue
                    def done(text, ms, who=who, seg=seg, c=call):
                        send_threadsafe({"t": "text", "who": who, "seg": seg, "text": text, "asr_ms": ms})
                        if text:
                            loop.call_soon_threadsafe(c.add, who, text)
                    self.asr.submit(pcm, done)
                elif t == "text" and call and m.get("text"):
                    call.add(m.get("who", "other"), m["text"], m.get("spk"))
                elif t == "jds":
                    await send({"t": "jds", "list": mock.list_jds(load_cfg())})
                elif t in ("turn", "report") and call:   # 等前面排队的识别做完，回答才完整
                    req = ("【候选人回答完毕】请按流程点评，并继续。", "say") if t == "turn" else ("【结束面试】本场实际时长约 %s 分钟。请输出点评报告。" % m.get("minutes", "?"), "report")
                    self.asr.submit(None, lambda text, ms, c=call, r=req: loop.call_soon_threadsafe(c.request, *r))
                elif t == "act" and call and getattr(call, "agent", None):      # 语音助理：确认卡上的按钮
                    loop.create_task(call.agent.on_click(m.get("id"), bool(m.get("ok"))))
                elif t == "screen" and call and getattr(call, "agent", None):   # 语音助理：笔记本发回的截图
                    call.agent.on_screen(m)
                elif t == "browser" and call and getattr(call, "agent", None):  # 语音助理：老板前台浏览器的网址
                    call.agent.on_browser(m)
                elif t == "actlog":
                    await send({"t": "actlog", "items": assistant.actlog_items(30) if assistant else []})
                elif t == "again" and call:
                    call.regen()
                elif t == "pause" and call:
                    call.paused = bool(m.get("on"))
                elif t == "stop":
                    if call: call.close(); call = None
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            if call: call.close()
            self.conns -= 1
            self.last = time.time()
            writer.close()

    async def idle_watch(self):
        while True:
            await asyncio.sleep(60)
            if self.conns == 0 and time.time() - self.last > IDLE_EXIT:
                log("idle exit"); os._exit(0)

async def main():
    D.mkdir(mode=0o700, exist_ok=True)
    if SOCK.exists():
        SOCK.unlink()
    b = Brain()
    srv = await asyncio.start_unix_server(b.handle, path=str(SOCK), limit=16 * 1024 * 1024)
    os.chmod(SOCK, 0o600)
    (D / "brain.pid").write_text(str(os.getpid()))
    log("brain up", os.getpid())
    asyncio.get_event_loop().create_task(b.idle_watch())
    async with srv:
        await srv.serve_forever()

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    asyncio.run(main())
