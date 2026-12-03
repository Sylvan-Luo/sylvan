# wechat-reply

替用户给微信好友「说人话」地回复。命令 `~/tools/wechat-reply/wxreply`。
它不自己实现读和发，而是把两个已有工具串起来：
- **读上下文**用 `wechat-read` 的 `wxr read`（直接读库，最准）；
- **发送**用 `wechat` 的 `wx send`（截图核对 + 每次发送前用户确认，已验证）。

核心价值在技能说明里——`~/.claude/skills/wechat-reply/SKILL.md` 讲怎么写出像用户本人发的、
真正给到对方需要的东西的回复（不客服腔、不 AI 腔、不瞎编、只回私聊）。

## 用法
```
wxreply who                    谁在等回复（未读私聊）= wxr unread
wxreply ctx 名字 [N]            读和某人最近 N 条消息（默认 25）= wxr read，起草前先读
wxreply draft 名字 内容          把拟好的回复试填进输入框、截图、不发送 = wx send --dry
wxreply send 名字 内容           确认后真正发送 = wx send（发送前先把收件人+原文给用户看过并同意）
```

## 流程
1. `wxreply who` 看谁未读（可选）。
2. `wxreply ctx 名字` 读准对方说了啥、要啥。
3. 起草回复（按 SKILL.md 的"说人话"要求）。
4. 把「收件人显示名 + 原文」给用户确认；可先 `wxreply draft` 试填。
5. 用户同意后 `wxreply send`，看返回 `verified` 照实汇报。

## 规矩
- 每次发送前确认收件人+原文（用户 2026-11-25 定）。只回私聊，群聊不发。不群发、不加好友、不频繁发。
- 涉及用户没交代清楚的具体承诺/事实，先用提问工具问用户，别替用户编。
- 发送时微信在笔记本屏幕前台闪 2~3 秒，提前说一句。

## 依赖
- 依赖 `~/tools/wechat-read`（wxr）和 `~/tools/wechat`（wx）；前提同它们（微信在笔记本运行并登录、通道可用）。
