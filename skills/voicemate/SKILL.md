---
name: voicemate
description: 语音助理 voicemate（“小安”）：老板在笔记本上直接说话、助理用真人声实时回答、可打断；能看老板屏幕上正在看的内容一起讨论、能查看和操作笔记本上的文件；权限和总控台一样（查会话/请示/日报/额度，给任何会话发消息、答复请示、验收打回、新开/中断/删除会话、记待办），执行前复述+确认卡。老板说“语音助理”“小安”“跟我语音聊天的助理”“语音窗口打不开/太慢/不说话”时用；改它的人设、音色、能力时也用。
---

# voicemate

- 老板用法：桌面「05 代码项目/语音助理voicemate」→ 双击「语音助理小安」→ 直接说话；一开口助理就停。
- 代码 `~/tools/voicemate`：`voicemate.py`（笔记本端，部署到 %LOCALAPPDATA%\callcue，import callcue.py）、`assistant.py`（人设 + 公司只读信息，mini 大脑 assistant 模式读取）、`tts_samples.py`（音色试听）。大脑是 `~/tools/callcue/brain.py`。细节和延迟见 README。
- 第二版（12-23）能执行动作：每个动作先复述并弹确认卡，口头“确认/对/发吧”或点按钮才执行；红线（钱、对外发消息、删除会话、提交作业）以及中断会话、新开会话、插队（steer）或带 urgent 的消息一律红卡、只认点按钮；卡片写目标全名+编号+原文。发出的消息开头是“（老板语音指示，经语音助理转达）”——员工收到就当老板直接指示。留痕 ~/claude-ui/run/company/voice-actions.log。
- 能看屏幕（截前台窗口给模型讨论，不落盘）、能查看和操作笔记本文件（files.py：ls/find/read/open 不确认；mkdir/copy/move/rename/zip/unzip/recycle/put/tidy 弹卡；删除只进回收站、覆盖、超 20 个、系统目录是红卡）。
- 改动作/人设在 assistant.py；文件测试只在桌面临时测试文件夹里做，测完移到回收站，不碰老板原有文件；自测只对自己新开的测试会话发，测完删；对会话的测试计划先 peer 后勤组长。离线检查要把 Agent._do 换成假的，别让口头“对”真发出去。
- 测试：`python voicemate.py --file x.wav`（静音回放）。碰老板麦克风、弹窗口前先报测试计划给组长。
