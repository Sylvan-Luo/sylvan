---
name: wechat
description: 用户的微信（Windows 笔记本上的微信 4.x）：看谁私聊了我、读某个好友的最近消息、给某个好友发/回微信、发文件、按微信号/手机号加好友，以及微信私聊提醒（会话台网页右上角）不工作时排查。用户说“微信”“谁给我发消息了”“给 X 发微信/回复 X”“读一下 X 的消息”“发个文件给 X”“加一下这个微信号/手机号”“微信提醒没反应”时用。群聊默认不发，只有白名单群可发。
---

# wechat — 微信私聊提醒 + 代发消息

命令是 `~/tools/wechat/wx`（细节、原理、限制见 `~/tools/wechat/README.md`）。

## 最常用
```
~/tools/wechat/wx status            # 监看是否正常、当前未读的私聊
~/tools/wechat/wx inbox 20          # 最近的私聊提醒
~/tools/wechat/wx read 名字          # 读这个私聊屏幕上最近的消息（会标成已读，先跟用户说一声）
~/tools/wechat/wx send 名字 内容 --dry   # 试填，不发
~/tools/wechat/wx send 名字 内容     # 真发
~/tools/wechat/wx sendfile 名字 文件  # 给私聊发一个文件（mini 上的本地路径，自动推到笔记本再发；--dry 试粘贴后清空不发）。发给自己用「文件传输助手」或 filehelper
~/tools/wechat/wx addfriend 微信号/手机号 验证语 [备注] --dry  # 加好友：试填验证语不发
~/tools/wechat/wx addfriend 微信号/手机号 验证语 [备注]        # 真发好友申请
```

## 发消息的规矩（必须遵守）
1. **每次发送前先确认**：把「发给谁（微信里显示的名字）」和「原文」完整给用户看，用户明确说可以才执行 `wx send`。
   用户只说了大意的，先起草给他看。用户 2026-11-25 选的就是“每次确认”。
2. **群聊默认不发；只有白名单群可发**（`~/tools/wechat/group-allow.txt`，一行一个群名，一字不差；加群要后勤组长批，工具会拒绝不在名单里的群）。发群消息同样先把原文给老板看。不群发、不频繁发——有被腾讯限制账号的风险。
3. 发完看返回的 `verified`；是 false 就去看笔记本上 `%LOCALAPPDATA%\ClaudeWx\last_send.png`
   （`tsx pull mac 'C:\Users\<WinUser>\AppData\Local\ClaudeWx\last_send.png'`），确认发出去没有，照实告诉用户。
4. 发送时微信会在用户屏幕前台闪 2～3 秒，提前说一句。
5. **多员工共用（2026-12-07）**：`wx send/sendfile/addfriend/read/show/hide` 自动和 pcctl 共用一把排队锁——别的员工在用鼠标键盘就排队；
   开始前等老板键鼠停手 20 秒（最多 10 分钟，等不到这次不发、报“老板一直在用电脑”，过会儿再试），做完把焦点还给老板原来的窗口、把他剪贴板里原来的东西放回去。不要绕开 wx 自己去点微信窗口。
   **只是读消息用 `wxr`**（读数据库，完全不动前台），不要用 `wx read`。

## 加好友的规矩（必须遵守）
1. **一次只加一个，加之前先给用户确认**：把「要加谁（微信号/手机号）」「验证语」「备注」给用户看，同意了才真发。
   先用 `--dry` 试填、截图核对（笔记本 `%LOCALAPPDATA%\ClaudeWx\add_6_filled.png`）再真发。
2. **不批量加、不频繁加、不加陌生人凑数**——加好友比发消息更容易被腾讯风控限号，低频、只加用户确实要加的人。
3. 验证语要像用户本人写的（见 [[wechat-voice]] 记忆：默认直给、有啥说啥，按对象调正式/随便）。
4. **`sent: true` 只在申请框真的关掉后才给**（12-07 修：以前点了按钮就算发了）；验证语/备注会 OCR 核对确实填进去了，没填进去就自动取消、不发（默认验证语绝不会发出去）；失败或结束时残留的申请框/添加朋友窗口自动关掉（等同取消）。
   返回里 `sent` 为 false，或想确认，去看笔记本上 `add_*.png`（add_3_searched 搜索结果、add_6_filled 填好的申请、add_7_sent 发送后）。
5. **首次真发时盯一下截图**：搜索框/搜索这几步已实测；名片「添加到通讯录」、填验证语、点发送这几步是按微信标准流程做的 OCR 定位，第一次对真人用时核对 add_6_filled / add_7_sent 确认点对了。
6. 加好友同样会让微信前台闪一下，提前说一句。

## 提醒不工作时
- `wx status` 看状态：`closed`＝微信主窗口被关到托盘、`minimized`＝最小化——这两种工具会在用户键鼠空闲时自动处理（约 10～60 秒）；关到托盘的会进入「托盘模式」（窗口在屏幕外、无任务栏按钮，照常能读，用户点托盘图标会自动挪回来）。用户说找不到微信窗口：`wx show`。一直不恢复看笔记本 agent.log；
  `compact`＝窗口太窄；“笔记本没连上”＝会话台的转发窗口或命令窗口没开 / 笔记本睡了。
- mini 轮询：`launchctl print gui/$(id -u)/com.user.wechat-watch`，日志 `~/.local/state/wechat/watch.log`。
- 笔记本进程：`wx start` 重启（会同步脚本）；日志 `%LOCALAPPDATA%\ClaudeWx\agent.log`。
- 误判：`wx private add 名字`（好友被当成群/免打扰好友也要提醒）、`wx groups add 名字`、`wx ignore add 名字`。
- `wx selftest` 塞一条假提醒，检查网页。
- 改了 `~/tools/wechat/win/*.py` 后执行 `wx start`（自动同步并重启笔记本进程）。
