---
name: wxbot
description: 手机接入 Claude：用户在微信里把 Claude 当联系人聊天（微信 ClawBot 通道，命令 wxbot），以及手机 Claude 应用的 Remote Control 常驻服务。用户说“微信里的 Claude / 微信机器人没反应、不回了”“重新扫码绑定微信机器人”“手机上连不上 mini / Claude 应用里看不到 Mac mini”时用；任何会话要把消息或文件发到用户手机微信时（“做完了微信告诉我”“发到我微信/手机上”）也用它的 wxbot send / sendfile。注意和 wechat 技能区分：wechat 是操作用户自己的微信号给别人发消息，这个是用户和 Claude 之间的专用通道。
---

# wxbot — 手机接入 Claude

细节见 `~/tools/wxbot/README.md`。

## 给用户手机发东西（发到他和 Claude 的专用聊天里，不需要确认）
```
wxbot send "跑完了：回测年化 12.3%，报告在桌面 02 研究报告"
wxbot sendfile ~/data/xx/report.pdf "回测报告"
```
只在用户要求、或长任务做完值得通知时发，别刷屏。失败（用户太久没在微信里说话）就照实说，改用别的方式送。

## 微信里不回 / 出问题
1. `wxbot status`：看绑定、后台服务、最近日志（`~/.local/state/wxbot/wxbot.log`）。
2. 服务没在跑或改过代码：`launchctl kickstart -k gui/$(id -u)/com.user.wxbot`。
3. 提示登录失效：`wxbot login --on-qr ~/tools/wxbot/show-qr`（放后台跑），二维码会弹到用户笔记本上，请他用手机微信扫并确认。
   二维码几分钟过期，先确认用户人在电脑前。
4. 会话台（~/claude-ui）没起来时微信会回“没送到”——按 claude-ui 的办法查，不要在网页会话里重启会话台。

## Claude 手机应用（Remote Control）
`launchctl print gui/$(id -u)/com.user.claude-rc | grep -E 'state|pid'` 看在不在跑，日志 `~/.local/state/claude-rc/rc.log`；
重启用 `launchctl kickstart -k`。手机上：Claude 应用 → Code → 环境「Mac mini」。工作目录 `~/claude-phone`（已信任，别删）。

## 规矩
- 只服务扫码绑定的那一个微信用户；不要改成接受别人的消息或群消息。
- `~/.local/state/wxbot/account.json` 是登录凭证，不要打印、不要拷进仓库。
