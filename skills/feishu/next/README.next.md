# feishu — 老板笔记本上的飞书桌面版：读消息（2026-12-21）+ 发消息（2026-12-23）

`~/tools/feishu/fs`（也在 ~/.local/bin/fs）。笔记本端脚本 `win/fsagent.ps1`，按哈希自动推到 `%LOCALAPPDATA%\ClaudeFs\`。

```
fs tenants                          飞书里登录的组织
fs chats [N] [--tenant 组织]         会话列表：名字、未读数、时间、预览
fs read 群名 [N] [--tenant 组织]      读这个会话最近 N 条：发送人、正文（--json 带消息 id，可去重）
fs send 群名 '一行文字' [--dry] [--tenant 组织]   发一行字（前台操作）；--dry 只试填、核对后删掉
```

## 原理
UI Automation 读飞书窗口（Electron）的无障碍树。飞书默认不生成网页无障碍树，脚本每次先对 Chrome_RenderWidgetHostHWND 发一次
WM_GETOBJECT / AccessibleObjectFromWindow（和读屏软件一样）把它“唤醒”。会话卡片 `a11y_feed_card_item*` 支持 Invoke，
可以不动鼠标、不抢前台地打开会话；消息在 Document「messenger-chat」里，每条是 `NewMessageContextMenuTrigger*`（AutomationId=消息 id），
发送人 `message-info-name*`，标题 `chatWindow_chatName*`（类名后面常带别的类，要按前缀匹配）。

## 规矩
- 不动鼠标键盘、不抢前台、不碰剪贴板；不读飞书本地数据、不取 token/cookie、不调飞书接口。
- read 会在飞书里打开会话＝老板点开看了：未读清零，群里可能显示“已读”。读完切回老板原来开着的会话（豆包工作这类单独区域的也认）。
- 读别的组织要切组织：切换前记下会话列表前 5 个名字作指纹，读完依次试其他组织直到对上指纹（组织栏顺序不代表当前组织）。
- 老板正在用飞书（飞书在前台、60 秒内有键鼠）时不切换会话/组织，直接报错，过一会儿再试。
- 飞书得开着（最小化可以；关到托盘不行）。

## 发送（fs send）
路径来自日常组 8dc8801d 12-21 的实测（~/data/<client>/fstest/fsprobe.ps1）：飞书窗口不在前台时 PostMessage 写字无效，输入框只有
TextPattern、没有 ValuePattern，所以只能前台写：
1. mini 上先 `pcctl lock 150`（等老板停手 20 秒、记下他的前台窗口）；笔记本上再判一次：飞书在前台且 60 秒内有键鼠就不动。
2. 会话名一字不差找卡片（必要时切组织）→ Invoke 打开 → 标题 `CurChat` 一字不差。
3. 找输入框：messenger-chat 里类名含 `editor-kit-container`（群）或 `ProseMirror`（单聊）的 Group。读出的文字去掉零宽空格 U+200B
   和占位提示「按住 右 Alt 说话」「发送给 <会话名>」后不为空 = 有草稿 → 不动、不发。
4. `SetFocus` 给输入框（会把飞书调到前台）→ 核对飞书在前台、焦点在这个输入框（或它的子元素）→ 逐字 `PostMessageW(顶层窗口, WM_CHAR)`
   （必须 W 版，A 版中文变乱码）→ `TextPattern.DocumentRange.GetText` 核对一字不差。
5. 回车前再核：老板这段时间没动过键鼠（GetLastInputInfo 的空闲时长 ≥ 我们开始后的时长；PostMessage/SetFocus 不算输入）、
   飞书在前台、标题没变、焦点在这个输入框、字没变 → `PostMessage VK_RETURN`。
6. 核对最后 5 条消息里有原句、输入框已空 → `verified`。`sent`=按过回车；sent 但没 verified：先 fs read，别直接重发。
7. finally：切回原会话、原组织；mini 上 `pcctl unlock` 还焦点。发送记录在 `~/.local/state/feishu/sent.log`。
- 任何一步对不上都不按回车；已经写了字就删掉——但只有在飞书在前台、焦点在这个输入框、老板没动过键鼠时才按退格，否则只报告残留（宁可留字，不删老板的东西）。
- 只支持一行（多行要 Shift+Enter，PostMessage 发不出带 Shift 的回车，会被当成直接发送），300 字以内。
- 发之前要先把内容给老板看过（或在老板明确授权的范围内），工具不判断内容。
- 测试：`--test-preenter` 照常写字、回车前故意判对不上，验证不发且删干净；只认名字带「测试」的会话。测试只发老板建的测试群，不发真人群。

## 已知限制
- 只读到已加载的消息（一屏左右），更早的要翻页，暂不支持；系统消息（入群等）不列出。
- 时间戳常在消息块外，`time` 多数为空；个别消息末尾会带上已读/回复人的名字。
- 发送不支持多行、图片、文件、@人；豆包工作这类在单独区域打开的会话不支持发送。

<!-- 测试计划（组长 7956003a 12-23 已批）：只对老板建的「后勤测试」群；S1 --dry；S2 真发「后勤测试1 请忽略」；S3 --test-preenter；
S4 不存在的群XYZ；S5 --tenant 切组织，切换前后各用 next/fsshot.sh 截一张图。每项之后核对测试群消息数、真实群的会话预览没变、焦点已还。
还要真机确认的一点：UIA SetFocus 会不会被记成键鼠输入（会的话 BossQuiet 要改成从 SetFocus 之后重新计时）。 -->
