---
name: callcue
description: 通话提词器 callcue（含模拟面试官模式）：老板在笔记本微信语音/视频里打电话（面试、客户沟通）时，实时识别对方的话并在置顶小窗给出可照念的台词。老板说“提词器”“打电话时帮我出台词”“面试时实时提示我怎么回答”“通话提词器打不开/没反应/太慢”“开通阿里云语音识别”时用；“模拟面试”“面试陪练”“AI 面试官”时也用；改它的模板、模型、识别引擎时也用。
---

# callcue（通话提词器）

- 老板用法：桌面「05 代码项目/通话提词器」里双击快捷方式 → 选模板（面试/客户沟通）→「通话背景…」填对方是谁、目的、底线 → 接通后点「▶ 开始」。
  快捷键 Ctrl+Alt+P 暂停、Ctrl+Alt+N 换个说法、Ctrl+Alt+C 清空。说明书同目录「通话提词器-使用说明.txt」。
- 「模拟面试官」模式（草稿，2026-12-16 起冻结，不再开发或推广，恢复等老板点名）：选 JD → AI 语音出题、听回答、点评追问，10 分钟后出一页点评 HTML；题库读量化组 ~/quant-prep/product。
- 代码 `~/tools/callcue`：`brain.py`（mini 大脑：mlx-whisper 识别 + 常驻 claude stream-json 出台词，按需由笔记本经 ssh 拉起）、
  `brain.sh`、`client/callcue.py`（笔记本端，部署在 %LOCALAPPDATA%\callcue）。架构、测试命令、延迟数据见 `~/tools/callcue/README.md`。
- 识别引擎：默认 mini 本地（免费）；Windows 凭据管理器里有 `callcue-dashscope`（阿里云百炼 API Key，老板自己用 `cmdkey /generic:callcue-dashscope /user:dashscope /pass` 存）就自动改用阿里云 paraformer-realtime-v2，断了自动退回。2026-12-07 已开通并存好 Key（百炼里描述为“callcue 通话提词器”的那把）；重建 Key 用 client/keyxfer.py，别把 Key 读进输出。
- 台词规则在 brain.py 的 COMMON/MODES：不编造经历，薪资/报价/工期/签约/见面只给“我确认一下再答复您”；面试读 ~/.callcue/config.json 里列的简历资料。
- 排查：笔记本 `%LOCALAPPDATA%\callcue\callcue.log`，mini `~/.callcue/brain.log`；`python callcue.py --selftest`。
- 红线：不替老板注册/充值云账号；Key 不落文件；测试要出声或弹窗时先 `pcctl lock`，不私自给任何人打电话。

- 面试模式（12-26 起）用 interview-answer 技能的档案出台词；**对方规定禁止外部辅助的面试和笔试不出实时台词，只做赛前练习**；被问有没有用 AI，只提示老板如实回答。
