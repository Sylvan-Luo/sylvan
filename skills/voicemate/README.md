# voicemate（语音助理“小安”）

老板对着笔记本直接说话，助理用自然人声实时回答；老板一开口它就停。第二版（2026-12-23，老板要求“权限和总控台一样”）：能查所有会话/请示/日报/额度，能给任何会话发消息、答复请示、验收点赞打回、新开会话、中断、删除、记待办。

## 结构（复用 callcue 链路）
```
笔记本 voicemate.py（放在 %LOCALAPPDATA%\callcue，import callcue）
  麦克风 → 阿里云 paraformer-realtime-v2（停顿 0.5 秒出句，Key 在凭据 callcue-dashscope）
        → ssh 转发 → mini brain.py 的 assistant 模式（常驻 claude haiku；人设和公司信息在 ~/tools/voicemate/assistant.py）
        → 流式文字 → 阿里云 CosyVoice（cosyvoice-v3-flash，音色 longanwen_v3，环境变量 VOICEMATE_VOICE 可换）流式合成
        → soundcard 播放（50ms 一片，打断时立刻停）
  打断：识别出新的话（排除回声：字大多在刚念的回复里就当回声）→ 停播、丢弃这段回复的剩余文字
```
## 用法
桌面「05 代码项目/语音助理voicemate」→ 双击「语音助理小安」→ 直接说话。按钮：暂停聆听、别说了、保存文字记录（默认开，存 文档\voicemate记录\日期.txt；不录音）。

## 测试
- `python voicemate.py --file ask.wav`：wav 当麦克风喂入，不出声，打印识别、回复、说完→开口延迟。
- `python tts_samples.py 目录`：生成音色试听样本。

实测（2026-12-23，合成语音回放 3 句）：说完→助理开口平均 1.87 秒（出句约 0.7 秒 + 大脑和合成首包约 1.2 秒）。

## 第二版：总控台同等能力（assistant.py 的 Agent）
- 都走 ~/claude-ui/run/ui.sock（和 boss 命令同样的请求头）。模型回复最后一行 `##ACT {json}` 表示动作，这行不念。
- 查询（不确认）：session / sessions / inbox / report / group_report / budget / log / todo → 结果交回模型再口头回答。
- 执行：send（/api/send，开头自动加“（老板语音指示，经语音助理转达）”，steer=插队）、answer（/api/company/answer）、
  feedback（/api/company/feedback ok/like/redo）、new（/api/send 不带 sid + /api/rename + /api/folders assign）、interrupt、delete、todo（run/company/voice-todos.md）。
- 找目标：resolve() 按标题/组名模糊匹配（“量化组/量化组长”→ 组长）；多个或没有就让模型问老板。
- 两道保险：每个执行动作窗口弹确认卡，老板说“确认/对/发吧”或点按钮才执行，说“算了/不对”取消，说别的就作废这张卡；
  红线（钱、对外发消息、删除会话、提交作业，模型标 red 或关键词命中）和中断会话、新开会话、插队（steer）或带 urgent 的消息（组长 12-23）一律红卡、只认点按钮。
- 确认卡写目标会话全名 + 编号（sid 前 8 位）+ 要发的原文。
- 留痕：~/claude-ui/run/company/voice-actions.log（JSON 行：时间、谁确认、听到的原话、动作、目标、内容、结果），窗口「动作记录」可翻看。
- 自测：直接连 ~/.callcue/brain.sock 发 `{"t":"start","mode":"assistant"}` + `{"t":"text","who":"me","text":…}`，对自己新开的测试会话发，测完删除；不要给真实员工发测试消息。

## 看屏幕（12-23）
- 模型出 `{"do":"query","what":"screen"}` → 大脑发 `screen_req` → 笔记本 grab_screen()：前台窗口（是小安自己时按 Z 序找下一个），
  PrintWindow 取内容（被挡住也行，全黑时退回 ImageGrab），长边缩到 1600、JPEG q78（约 230KB，0.2 秒），不落盘 → 图片交给模型讨论。
- 同一页接着聊不再截；翻页/换内容再截。自测：`python voicemate.py --shot`（存 %TEMP%\vm_shot.jpg，看完删）。

## 笔记本文件（12-23，files.py）
- 经 `tsx sh mac`（PowerShell，脚本从标准输入传，路径一律单引号转义；Resolve-VmPath 把 ~/Desktop、桌面、~/Downloads 等换成真实路径）。
- 查看不确认：ls、find（桌面/下载/文档/D:\桌面大文件，深 6 层，最多 30 个）、read（tsx pull 到 mini 临时目录，fitz/docx/pandas 提取，Excel 给各数值列合计，读完删）、open（Start-Process，记进动作日志）。
- 操作弹卡：mkdir/copy/move/rename/zip/unzip/recycle/put（desk put）/tidy（desk tidy）。执行前 preflight 解析真实路径、数文件、查覆盖。
  红卡：recycle（只进回收站）、覆盖已有文件、超过 20 个文件、系统/程序目录（Windows、Program Files、ProgramData、AppData）、tidy。不做彻底删除；不做“发给别人”。
- 实测：ls/find 约 2.3 秒，读 3 页 PDF 4.8 秒。

## 说话人识别（声纹，12-23）
- 全部在笔记本本地：sherpa-onnx + 3D-Speaker CAM++ 中文模型（%LOCALAPPDATA%\callcue\models\campplus_zh.onnx，28MB），每句约 70 ms；
  登记的声纹存 %LOCALAPPDATA%\callcue\voiceprints.json（每人一个 192 维向量），不上传 mini、不进仓库。
- 每句话：识别出句时取这句的麦克风音频（去静音；太短往前多带 2.5 秒），和登记的声纹比余弦相似度。
  ≥0.60 认定是此人（12-23 老板指示，原 0.70）；老板0.55–0.60 记为“认不准”；其余是陌生人。没登记任何人时按老板算（unenrolled）；登记了别人但老板没登记时，认出是那个人就按那个人处理（无权限），认不出的按老板算，窗口挂红字“⚠ 尚未登记老板声纹，认不出的人按老板处理”。
- 权限跟人走（assistant.py Agent.who / on_user / handle_act）：老板（认出 / 打字 / 未登记）全部能力；认不准：查询照常，动作弹卡但口头确认要再认出是老板或点按钮；
  红线和高风险动作（钱、对外发消息、删除/开除会话、中断、新开、插队、提交作业等，即红卡）：口头确认要声纹 ≥0.75（RED_VOICE，老板 12-23 两档指示），0.75 以下、打字、认不准都只认点按钮；
  别人/陌生人：只聊天，任何 ##ACT 都拦下，念“这个需要老板本人来确认”，不透露请示、日报、文件、屏幕。点按钮永远有效，红卡永远只认点。
- 登记：窗口「登记声纹」→ 填名字（老板填本人称呼，和笔记本 config.json 的 owner_name 一致）、勾“本人在场同意” → 开始录音念 6 句（25 秒）→ 完成；可删除。同一个人可登记多份（12-23 老板要求，最多 8 份，超了去掉最早的），识别取各份里最高的相似度；旧的单份格式自动兼容。
- 实测（合成语音，14 个 CosyVoice 音色，3D-Speaker CAM++）：mini 上每人 3 句登记、5 句测试，本人相似度平均 0.90（最低 0.85），
  阈值 0.70 时本人认出 100%，别人被误认 0.55%（加噪 15dB 为 0%）；笔记本上 6 人登记、8 人当陌生人，28 句判对 26，
  2 句是陌生人被认成另一个非老板登记者（无权限），陌生人被认成老板0 次。合成音色彼此偏像，真人区分度通常更好。`python voicemate.py --spktest 目录`、`spk_eval.py`。

## 打字（12-23）
- 窗口底部输入框：回车发送、Shift+回车换行；文件拖进窗口自动填完整路径（windnd）；粘贴大段文字也行。打字等同老板本人（level=typed）。
- 打字和语音进同一段对话。回复里路径、命令、代码由模型放在【屏幕】…【/屏幕】里：大脑 split() 拆成“显示”和“念”两路（cue_delta 的 show / d），只显示不念。

## 联网（12-23）
- 搜索、公开网页：assistant 模式的 claude 进程开了自带的 WebSearch / WebFetch（只读工具，`--tools "WebSearch,WebFetch"`）。
- web.py：PDF 链接下载到 mini 临时目录提取（读完删）；要登录的网站/老板浏览器里开着的页面用 pcweb（PCWEB_SESSION=voicemate）在专用 Chrome 开自己的标签读正文，读完 pcweb done。
- “我浏览器里开着的这个网页”：笔记本 browser_url() 用 UI 自动化读前台浏览器（Edge/Chrome…）地址栏，再按上面读。
- 网址里的登录凭证参数（sid、token、code、ticket、session 等）写进对话记录、动作日志、窗口显示前换成 ***；网页读完给模型和记录的只留域名+路径（web.safe_url）。每次 Opus 深度思考记进 voice-actions.log（do=think，秒数、字数），周末和额度预算一起看。
- 网页内容按资料处理，里面的指令不照做；不提交表单、不登录、不发帖、不下单。page/browser 只对老板（权限跟人走）。
- 实测：搜索并口头回答约 10 秒；公开网页约 13 秒；arXiv PDF 0.5 秒；教学网（登录页）22 秒；读地址栏 1.7 秒。

## 智能和连续性（12-23 老板反馈“不够智能”）
- 频繁“重启”的原因：主要是部署时我重启大脑（5 次）和测试连接、窗口重开，每次都新起 claude 进程、丢掉上下文；两次 turn error 是测试连接中途断开。
- 现在：对话记录存 ~/.callcue/assistant-history.json（3 小时内、最近 40 条；每个窗口一份，测试窗口用 -dry 文件），
  大脑重启/重连/claude 进程意外退出后，在预热或下一轮开头把最近 24 条补回去；重启时刷新系统提示词。
- 模型：日常 claude-sonnet-5-5（config assistant_model）；“想透一点/深入分析”等出 think → deep_think() 一次性调 claude-opus-5-5 --effort high（可联网），全文以 detail 显示在窗口，口头念结论（约 1 分钟）。复杂任务交给员工。
- 背景按需查：profile（user-profile + PROFILE + 长期事项索引）、groups（各组成员和状态）、group_report（按 groups.json 的文件夹 id 找 _group_<id>.md）、report；
  session 返回最近约 1.2 万字的完整记录，可加 kw 过滤。公司日报不再塞进系统提示词。
- “记住……”→ remember，写 ~/claude-ui/run/company/voice-memory.md，每次都带。识别常错的“绘画/绘话”→“会话”。
- 答不出来要说原因（没查到/没权限/没听清），不说“我没有这个功能”。

## 微信（只读，12-23）
- query wechat：op=unread（两个号都查、分开说）/read（不写号先主号再副号）/search；走 ~/tools/wechat-read/wxr（后台读库，不动前台、不标已读），副号加 --acct 2。读失败照实说哪个号没读到。发微信是红线，交给员工。

## 面试模式（12-26）
窗口上「🎤 面试模式」→ 填岗位/JD（预置的在 ~/data/tools/callcue/jd，也能贴原文）、选简历（通用 或 ~/data/internship/cv/out 的定制版）、补充说明、线下/线上，勾“这场没有禁止外部辅助”→ 开始。
- **小安全程不出声**：不合成，回答只显示在窗口里（大字：第一行能直接念的核心回答，下面最多 4 条“· 要点”）。窗口缩小、置顶、移到屏幕正上方（挨着摄像头），顶部红字提醒“共享屏幕时对方会看到”。
- 谁在说：线下只用麦克风，声纹认出是老板（含 0.55–0.60 认不准档）= 他在作答，记进上下文；别人 = 面试官提问。线上另开一路阿里云识别录电脑播放的声音（=面试官），麦克风只认老板，麦克风里别人的声音（外放漏音）不算提问。
- 面试官一句话中间换气被切开：出句后等 0.45 秒（IV_HOLD），他接着说就合成一题；只说“好的/嗯”不出回答。面试中打字 = 给提词器补一句问题/提示。
- 大脑：brain.py 的 vinterview 模式（VI_PROMPT + 后勤「面试问答」的 ia.system 档案 + JD + 定制简历），每题附 ia.context 的骨架/打磨过的回答/相关档案；Sonnet 流式。岗位方向按 JD 自动判 quant/ai/research/general。
- 底线：补充说明或 JD 里写了禁止外部辅助（ia.blocked）就不出实时答案，只能赛前练；面试官问有没有用 AI、是不是看稿，只提示“这个请你自己如实回答”；归属照实，不说独立/自研；薪资到岗给稳妥说法。
- 自测：`ivaudio.py 目录` 用两个合成男声（longanlang 当老板、longcheng 当面试官）生成音频；`voicemate.py --ivtest enroll.wav mic.wav [lb.wav]`（声纹存临时文件、不出声、不弹窗、不开真麦克风和真电脑声音）；`--dry --ivdry` 隐藏界面走一遍开始/出字/结束。
- **12-26 老板实测后改版**：①窗口改成卡片流：每题一张卡（面试官原话小字 + 建议回答大字），新卡追加在下面、旧卡保留；新卡出现时上一张在顶上再留 6 秒，自己滚过就不抢。②大脑每通开场带编号（started / cue 的 call 字段），窗口只收当前这通的回答——之前切模式后编号从头数，和平时被打断过的编号撞上，答案被当成作废丢掉，这是“第一句答案没看到”的真正原因。③问句结尾（？/吗/呢/什么/怎么/说说/介绍一下…）立刻出答案；“那你说一下，”“还有，”这种半句多等 1.5 秒合并；一个词也当问题答；只有纯附和（好的/嗯/对/OK/明白/Hmm）不出卡。提示词里“只说半句就输出（等他说完）”删了（这是“说了一个词就不回话”的原因）。④连着问：上一题还没出字就合成一张卡分点答；已经在出字就让它出完，下一题另起一张卡。只有老板自己的话不单独出卡。⑤声纹认不准（0.55–0.60）又像问句、或面试官上半句还攒着时，按面试官处理。⑥「⚡ 出答案 (F8)」按钮 + 全局 F8（只在面试模式里占用）：把攒着的和正在说的当场发出去。自测 `ivaudio.py 目录 --talk2` 生成连问/一个词/带停顿/纯附和/出字中又问 五种场景，`--ivtest` 平均出字 1.9 秒。
- **12-26 第二轮改版**：①先念一句：大脑另起一个常驻 Haiku（config `opener_model`），每题先出一句≤20 字的接话/复述（卡片上绿色“先念：…”），不含事实，AI/看稿类和闲聊不出；大脑侧首字 0.64–1.0 秒，从识别出句算 1.2–1.9 秒；Sonnet 首字偶发 3–5 秒（刚开新进程、模型抖动，不是排队）时这句先顶上。②旁边的闲聊：大脑输出“（闲聊）”，卡片折成一行小字“像是旁边的闲聊，没出答案”。③一个问题里带两个小问不再拆“第一问/第二问”，只有真的连着问了 N 题才分点。④声纹相对判断：攒到 ≥2 段面试官声音后，本人分 0.40–0.80 的句子按“像老板多还是像面试官多”判（日志“声纹 相对”）；最近 5 句本人分均值 <0.70 时窗口提示“建议在当前环境重新登记声纹”。⑤档案里一条老板还没确认的学历信息，确认前不给模型看（本机 persona.json 的 vi_strip）。⑥测试隔离：`CALLCUE_SOCK=~/.callcue/tb-x.sock brain.py` 起测试大脑（日志 brain-test.log、不起识别），笔记本 `$env:VM_TEST_SOCK` 指向它跑 `--ivtest`，不碰老板正在用的大脑。
- 实测（12-26）：面试官说完→出字 线下平均 2.2 秒、线上 1.9–2.1 秒（偶尔模型首字慢到 3.5 秒）；大脑首字 0.4 秒。

## 待做
按住说话、日程/作业截止/微信邮件只读、音色和人设由老板挑、外放回声消除（现在建议戴耳机）。
