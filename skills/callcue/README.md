# callcue（通话提词器）

微信语音/视频通话时，实时听对方说话，几秒内给出一句可以照着念的台词（面试 / 客户沟通两套模板）。

## 结构
```
笔记本 callcue.py（tkinter 置顶小窗）
  ├─ 采音：soundcard，WASAPI loopback = 对方，默认麦克风 = 自己；能量断句（停顿 0.8s 算一句），说话中每 0.5s 先发一块
  ├─ 识别（可替换）：mini（音频发到 mini，whisper-large-v3-turbo，默认）| aliyun（百炼 paraformer-realtime-v2，笔记本直连，
  │                 Key 在 Windows 凭据管理器 callcue-dashscope；有 Key 自动用，连不上自动退回 mini）
  └─ ssh -L 127.0.0.1:47391 → mini ~/.callcue/brain.sock（远端命令 brain.sh：没在跑就拉起大脑，连接断开即结束）
mini brain.py（~/.venvs/callcue，按需拉起，30 分钟没连接自己退出）
  ├─ mlx-whisper 识别（单线程，模型缓存在 ~/data 的 HF 缓存）
  └─ 每通电话一个常驻 `claude -p --input-format stream-json` 进程（haiku，无工具、不存会话），开通话时先预热一轮
```
协议见 brain.py 文件头。配置：mini `~/.callcue/config.json`（model、asr_repo、各模板读的背景资料文件），
笔记本 `%LOCALAPPDATA%\callcue\config.json`（覆盖 callcue.py 里的 DEFAULT_CONF：ssh 主机、端口、silence、font、asr）。

## 模拟面试官模式（2026-12-08 草稿；2026-12-16 随 D 线一起冻结：代码保留，不再开发或推广，恢复等老板点名）
- 2026-12-23 老板点名恢复使用：新增「导师面谈」模拟——JD 首行写 `模式：导师面谈` 就不用量化题库，改由 AI 扮演 JD 里描述的老师自然聊天、最后出《导师面谈模拟反馈》（mock.is_advisor / build_advisor_system；profile_files 加了 mock）。预置 jd/导师面谈-张文涛.md。改动前备份 brain.py.bak-20261223、mock.py.bak-20261223。
- 窗口左上选「模拟面试官」，右边选 JD（预置在 mini ~/data/tools/callcue/jd/*.md，首行 `方向：综合` 选题组；或选“自定义”用「通话背景」里粘贴的 JD）→「▶ 开始」。
- 面试官（claude-sonnet-5-5，config 的 mock_model）用 Windows 自带中文语音 Huihui 念题；候选人对着麦克风答，停 2.5 秒（answer_silence）或按「我答完了」/Ctrl+Alt+N 视为答完 → 一句点评 + 追问或下一题。
- 10 分钟（mock_minutes）后答完自动收尾，或点「结束并出点评」→ 生成一页点评 HTML 存到 文档\callcue记录\模拟面试点评-时间.html 并打开（可打印成 PDF）。
- 题库：mock.py 解析量化组绿宝书 ~/quant-prep/product/分册*.md（167 题，只读），按量化组 ~/quant-prep/mock/题组.md 的方向题组（概率/期望/随机过程/期权/编程与统计/综合，热身→难题）出题；JD 首行写「方向：期权」选组，没写用综合。评分四项（思路/正确性/表达/追问应对）、点评按 反馈报告模板.md 结构；开场说明是 AI 并征求转写同意，不同解法不当场判错（量化组 12-08 三条硬约束）。题库是量化组的付费产品，不进本仓库。
- 测试：`pythonw callcue.py --demo-mock`（静音、注入 3 段文字回答，最后出点评页；会弹窗和打开浏览器，先 `pcctl lock`）。

## 部署 / 更新笔记本端
客户沟通模式把 `~/.callcue/config.json` 的 rules_files.client（= client-comm 的 references/outsourcing.md）整份放进系统提示当规则，手册更新后下一通电话自动生效。
笔记本 `%LOCALAPPDATA%\callcue\config.json` 必须写 `ssh_config`（ClaudeHub 给的 ssh 配置文件）和 `hosts`（中转、直连两个主机别名），本机副本在 ~/data/tools/callcue/laptop/config.json（不进仓库）。
```bash
tsx push mac -f ~/tools/callcue/client/callcue.py -d 'C:\Users\<用户>\AppData\Local\callcue'
tsx sh mac 'python -m pip install --user -i https://pypi.tuna.tsinghua.edu.cn/simple soundcard'   # 只需一次；websocket-client、numpy 已有
```
快捷方式：`%LOCALAPPDATA%\callcue\通话提词器.lnk`（pythonw callcue.py），已 desk put 到桌面「05 代码项目/通话提词器」。

## 测试
- `python callcue.py --selftest`：采 15 秒两路音量 + 连一次大脑
- `python callcue.py --file x.wav`：把 16k 单声道 wav 按实时节奏喂给断句器 → 大脑，打印识别、台词、延迟（不出声）
- `pythonw callcue.py --demo x.wav`：开窗口、自动开始、小音量用扬声器播放 wav 让 loopback 采（会出声、会弹窗，先 `pcctl lock`）
- `python callcue.py --file x.wav --cloud`：同上，但对方声道走阿里云
- `python keyxfer.py <专用Chrome标签ID前缀>`：把百炼“创建 API Key”弹窗里的 Key 直接写进凭据管理器（不打印）。读含 Key 的页面时绝不用 pcweb text/shot
- `python callcue.py --cloudtest`：测阿里云连通（没 Key 用假 Key，应 401）
- mini：`brain.sh ensure|stop`，日志 `~/.callcue/brain.log`；笔记本日志 `%LOCALAPPDATA%\callcue\callcue.log`（含每句延迟）

实测（2026-12-07）：阿里云识别（已开通，Key 在凭据 callcue-dashscope）对方说完→识别完 1.0s、→首字 2.2s、→整句 2.8s；mini 识别：对方说完 → 首字 2.3–2.8s，→ 整句约 3.1s；其中断句等待 0.8s、识别 0.4s、出台词首字 0.65s，其余是中转网络。

## 注意
- 默认不录音；文字记录只在勾选时存笔记本 文档\callcue记录\。通话背景存 %LOCALAPPDATA%\callcue\background.txt。
- API Key 只在凭据管理器里，代码每次读出来直接用，不写文件、不打日志。
- 出台词走本账号 Claude 额度（haiku，每句一轮，很少）。
- 外放时麦克风会收进对方声音（对方说话期间已屏蔽麦克风，停顿时仍可能误收），建议戴耳机。

## 面试档案（12-26）
面试模式的背景改用后勤「面试问答」的 interview-answer（`ia.system` 开场、每句对方的话附 `ia.context`），代替旧简历文件；档案在 ~/data/interview-kb，每次读最新的。通话背景里写了禁止外部辅助（`ia.blocked`）就整场拒答。对方问有没有用 AI、是不是看稿，只出“（这个请你自己如实回答，别照念）”。
- 待做（模拟面试官解冻时）：mock 模式的 profile_files 还读旧简历文件（有“年化 46%”“自研”这类说法），解冻时改成 ia.system（a9013aa8 12-26 提醒）。

## 本机个人信息（不进仓库，12-26）
- 大脑（brain.py / mock.py / voicemate 的 assistant.py）里不写本人姓名、学校、年级，统一用 `{ME}` 占位，运行时从 mini 上的 `~/.callcue/persona.json` 读：
  `{"name": "称呼", "enroll_year": 入学年份, "facts": "一句基本事实（{grade} 占年级）", "vi_rules": ["面试模式额外规则"], "vi_strip": ["档案里本人还没确认、先不给模型看的原文片段"]}`。没有这个文件时称呼用“用户”。
- 笔记本端 voicemate.py 的本人称呼（也是声纹登记名）读 `%LOCALAPPDATA%\callcue\config.json` 的 `owner_name`，没写时是“老板”。

## 12-30 大脑经 ssh 拉不起来（事故）
- 现象：12-30 10:56–12:02 老板开会用小安面试模式，笔记本一直报 `callcue brain FAILED`，brain.out 是 `nohup: can't detach from console: No such process`。笔记本经 ssh（没有终端）调 brain.sh 时，macOS 的 nohup 失败，大脑起不来。12-26 还正常，之后系统更新（27.2.1）改了 nohup 的行为。
- 修：brain.sh 不再用 nohup，改成 `( trap '' HUP; exec $PY $SRC ) … &!`；第一种方式的进程没了就再用 Python `start_new_session` 拉一次。都在笔记本→mini 的真实 ssh 线路上测过（含故意让第一种失败）。
- 防再犯：①小安窗口连不上大脑超过 8 秒，顶上挂红色横幅“大脑没连上”（`--dry` 加环境变量 `VM_TEST_BRAIN_FAIL=1` 可演练）；②`selftest_launch.sh` 由哨兵每 12 小时经同一条 ssh 线路拉一个假大脑，失败才叫醒维护会话。
