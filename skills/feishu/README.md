# feishu — 读老板笔记本上的飞书桌面版（只读版，2026-12-21）

`~/tools/feishu/fs`（也在 ~/.local/bin/fs）。笔记本端脚本 `win/fsagent.ps1`，按哈希自动推到 `%LOCALAPPDATA%\ClaudeFs\`。

```
fs tenants                          飞书里登录的组织
fs chats [N] [--tenant 组织]         会话列表：名字、未读数、时间、预览
fs read 群名 [N] [--tenant 组织]      读这个会话最近 N 条：发送人、正文（--json 带消息 id，可去重）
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

## 已知限制
- 只读到已加载的消息（一屏左右），更早的要翻页，暂不支持；系统消息（入群等）不列出。
- 时间戳常在消息块外，`time` 多数为空；个别消息末尾会带上已读/回复人的名字。
- 发送：还没做（排在 12-22 额度重置后；要走 wx 同款前台规矩、先给老板看、测试只发测试群/备忘）。
