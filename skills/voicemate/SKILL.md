---
name: voicemate
description: 语音助理 voicemate（“小安”）：老板在笔记本上直接说话、助理用真人声实时回答、可打断，能读总控台待拍板请示和公司日报。老板说“语音助理”“小安”“跟我语音聊天的助理”“语音窗口打不开/太慢/不说话”时用；改它的人设、音色、能力时也用。
---

# voicemate

- 老板用法：桌面「05 代码项目/语音助理voicemate」→ 双击「语音助理小安」→ 直接说话；一开口助理就停。
- 代码 `~/tools/voicemate`：`voicemate.py`（笔记本端，部署到 %LOCALAPPDATA%\callcue，import callcue.py）、`assistant.py`（人设 + 公司只读信息，mini 大脑 assistant 模式读取）、`tts_samples.py`（音色试听）。大脑是 `~/tools/callcue/brain.py`。细节和延迟见 README。
- 第一版只读：不派活、不答复请示、不发消息。加写操作时必须先复述、等老板口头确认；钱、对外发消息、删除、提交作业只能转成总控台请示。
- 测试：`python voicemate.py --file x.wav`（静音回放）。碰老板麦克风、弹窗口前先报测试计划给组长。
