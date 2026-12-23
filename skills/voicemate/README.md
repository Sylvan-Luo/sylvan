# voicemate（语音助理“小安”）

老板对着笔记本直接说话，助理用自然人声实时回答；老板一开口它就停。第一版只读公司信息（总控台待拍板请示、最近完成汇报、最新公司日报）。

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

## 第二版待做
按住说话模式、派活/答复请示（复述+口头确认后调总控台）、记待办、日程/作业截止/微信邮件只读、音色和人设由老板挑、外放回声消除（现在建议戴耳机）。
