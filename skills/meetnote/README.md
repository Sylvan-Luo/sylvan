# meetnote（会议记录）

> **已知问题（2026-12-30）**：实际开腾讯会议、戴蓝牙耳机时，“会议声音”一路只录到杂音，没有人声，整场会别人的发言都丢了。很可能的原因：蓝牙耳机有“耳机”和“Hands-Free”两个播放设备，当时只录默认的那个，腾讯会议的声音走了另一个（没有实测证实）。当天已改成**所有播放设备各录一路**，但只在笔记本自带扬声器上测过能正常启动和结束，**还没用真的腾讯会议 + 蓝牙耳机验证**。验证之前不要拿它单独记重要的会：同时请主持人开腾讯会议自带的录制/纪要，或另外录屏；开会后一两分钟就 `meetnote sync`，看转写里有没有对方的整句话（`meetnote ls` 显示“有电平”不代表录到了人声）。

开线上会（腾讯会议、飞书、微信语音都行）时，把电脑里放出来的别人的声音和自己的麦克风录下来，在 mini 上本地转成文字，再由会话整理成纪要和待办。

## 用法
- 老板：会前双击桌面「05 代码项目/会议记录/开始会议记录.cmd」，出现小窗「● 正在记录」；会后点「结束并整理」（或直接关窗）。
- 会话：
  ```
  meetnote install        装/更新笔记本端和桌面快捷方式
  meetnote start | stop   远程开始 / 结束（start 后面的参数原样传给录音程序，如 --min --seconds 600）
  meetnote ls             笔记本上的会话和两路音量
  meetnote sync           拉音频 + 转写，等转写完；结果在 ~/data/tools/meetnote/sessions/<开始时间>/transcript.md
  meetnote poll           同上但不等、不出声，录完且转写齐了才打印一行；配合 cui-watch check 5 "meetnote poll" 用
  meetnote clean <会话>   删两边的录音（转写、纪要保留）
  ```
- 转写完由会话读 transcript.md 写纪要：结论、待办（谁、做什么、什么时候）、老板自己要做的、没听清要核对的地方。

## 结构
```
笔记本 %LOCALAPPDATA%\meetnote\meetnote_rec.py（tkinter 小窗，只录音、不联网）
  ├─ soundcard：默认扬声器的 loopback = 会议里其他人；默认麦克风 = 自己。换耳机会自动重开
  └─ sessions\<开始时间>\out\{sys,mic}_序号_起始毫秒.wav（16k 单声道，每段 45–75 秒，在安静处切）；status.json、done、stop
mini  meetnote（python3）经 tsx 把 out\ 里录好的段挪进 batch_* 拉回来，核对大小后在笔记本上归到 sent\
      transcribe.py（~/.venvs/callcue 的 mlx-whisper，large-v3-turbo，经 mlxq 排队）→ asr/*.json → transcript.md
```
- 常见词（专有名词）写在 `~/data/tools/meetnote/hotwords.txt`（一行，顿号分隔；某一场单独的放会话目录里），会放进识别提示。
- 麦克风那路：和会议声音同步、又不比它响多少的部分当成外放漏音静掉（回声强度按每段自己估），所以不戴耳机也能分清“会议 / 我”。

## 依赖和前提
- 笔记本：python、soundcard、numpy（callcue 已装）；会话台窗口开着（tsx 能连）。mini：~/.venvs/callcue、mlxq。
- **电脑不能静音**：这台笔记本的 loopback 跟着系统音量走，静音时录到的是 0。音量开得小没关系（存盘前自动放大，1% 音量实测可识别）。
- 分不出会议里是谁在说话，只有“会议”和“我”两路；纪要里的“谁负责”靠内容判断，拿不准的要标出来。

## 注意
- 录的是别人的声音：只做本人笔记用，建议开会前跟对方说一声；录音不传第三方，转写在 mini 本地；纪要确认后 `meetnote clean`。
- 会议声音连续 30 分钟没动静自动结束，最长 5 小时。mini 的 GPU 排队时转写会晚一些，不影响录音。
- 测试时要出声先 `pcctl lock`，并把系统音量、静音状态还原。
