---
name: meetnote
description: 会议记录 meetnote：老板在笔记本上开线上会（腾讯会议、飞书会议、微信语音等）时，录下电脑里别人的声音和他自己的麦克风，mini 本地转成文字，再整理成会议纪要和待办。老板说“帮我记一下这个会”“听电脑音频做会议记录”“开会帮我记待办”“会议纪要”“刚才会上说了什么/我们要干什么”“会议记录的小窗口打不开/没录到”时用。
---

# meetnote（会议记录）

- 老板用法：会前双击桌面「05 代码项目/会议记录/开始会议记录.cmd」→ 小窗「● 正在记录」；会后点「结束并整理」。**电脑不能静音**（静音时录不到别人的声音，音量小没关系）。
- 会话这边：会前 `cui-watch check 5 "meetnote poll" "会议录完了：读转写写纪要"`；被叫醒后读 `~/data/tools/meetnote/sessions/<开始时间>/transcript.md` 写纪要，用完 `cui-watch off check`。
  也可以 `meetnote start` / `meetnote stop` 远程开关，`meetnote ls` 看两路有没有声音，`meetnote sync` 立刻拉取并转写。
- 纪要写法：先结论，再待办表（谁、做什么、什么时候），单列老板自己要做的事和会上答应的事，最后列没听清、要找人核对的地方。转写分不出是谁在说，“谁负责”拿不准就写“待确认”，不要猜。专有名词先写进 `~/data/tools/meetnote/hotwords.txt`。
- 录音只在笔记本和 mini 上，不传第三方；纪要交付并确认后 `meetnote clean <会话>` 删录音。提醒老板开会前跟对方说一声在做记录。
- 细节、结构、排查见 `~/tools/meetnote/README.md`；笔记本日志在 `%LOCALAPPDATA%\meetnote\sessions\<会话>\rec.log`。
