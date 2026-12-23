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

## 待做
按住说话、日程/作业截止/微信邮件只读、音色和人设由老板挑、外放回声消除（现在建议戴耳机）。
