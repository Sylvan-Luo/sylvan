# wxbot — 手机接入 Claude（微信联系人 + Claude 应用 Remote Control）

两条路，都指挥这台 mini 上的 Claude：

| 入口 | 怎么用 | 后台服务 |
|---|---|---|
| 微信 | 微信里的「微信 ClawBot」联系人，直接发消息 | LaunchAgent `com.user.wxbot`（`wxbot run`） |
| Claude 手机应用 | 应用里 Code 页 → 选环境「Mac mini」 | LaunchAgent `com.user.claude-rc`（`rc/start.sh`） |

## 微信（wxbot）

- 通道：腾讯官方的「微信 ClawBot」（iLink Bot 接口 `ilinkai.weixin.qq.com`，扫码绑定、长轮询收消息、不需要公网地址）。
  协议照官方开源插件 `@tencent-weixin/openclaw-weixin`（MIT，对齐 2.4.10）用 Python 标准库重写，只有二维码图片用 segno。
- 执行：消息经 unix socket 转给 Claude 会话台（`~/claude-ui`）的 `/api/send`，所以微信开的会话（标题「微信：…」）在会话台网页上
  也能看、能接着聊，磁盘权限、tsx 等和网页会话一样。回复来自会话台事件流：每段写完的文字发回微信（20 秒内的合并成一条）。
- 只认扫码绑定的那个微信用户，别人的消息和群消息一律忽略。

微信里的命令：`/new [第一句话]`、`/list`、`/use 序号`、`/stop`、`/status`、`/help`。
Claude 需要许可 / 提问 / 提交计划时会发到微信：回 `y` 允许、`a` 本对话都允许、`n` 拒绝（或写理由）；提问回序号或直接写答案。
能收：文字、语音（用微信给的转写文字）、图片（直接给 Claude 看）、文件和视频（存到 `~/.local/state/wxbot/inbox/`）。

命令行（任何会话都能用）：

```
wxbot status                    # 绑定、后台服务、最近日志
wxbot send 文字                  # 给用户微信发一条（比如长任务做完了通知他）
wxbot sendfile 路径 [说明]        # 发文件/图片/视频到用户微信（--as-file：图片按文件发，不压缩）
wxbot login --on-qr ~/tools/wxbot/show-qr   # 重新扫码：二维码图片弹到用户笔记本上（下载文件夹）
wxbot logout                    # 删除本机保存的登录
```

- 状态目录 `~/.local/state/wxbot/`（700）：`account.json`（登录凭证，600，不进仓库）、`state.json`、`wxbot.log`、`inbox/`。
- 重启服务：`launchctl kickstart -k gui/$(id -u)/com.user.wxbot`（改了代码后要重启）。
  卸载：`launchctl bootout gui/$(id -u)/com.user.wxbot && rm ~/Library/LaunchAgents/com.user.wxbot.plist`。
- 登录失效（日志里「-14」，`wxbot status` 会提示）：重新 `wxbot login`。扫码时手机若显示数字要求输入，写进状态目录的 `verify_code` 文件。
- 给用户发消息要带他最近一条消息的 context_token（存在 state.json）；用户很久没在微信里说话时主动发送可能失败（腾讯没公布窗口多长）。
- 会话台重启时：正在等的回复会在重连后补发；微信消息照收，会话台没起来时回一句“没送到”。

## Claude 手机应用（Remote Control）

- `claude remote-control` 必须从已信任的项目目录启动，所以专门建了 `~/claude-phone`（2026-12-02 用户同意后替他确认了信任，
  并回答了一次性的 “Enable Remote Control?”）。手机上开的会话工作目录在那里，记忆目录软链到家目录那份
  （`~/.claude/projects/-Users-motor-claude-phone/memory`）。
- 服务经 `~/claude-ui/bin/claude-ui-host` 启动（沿用它的完全磁盘访问授权），日志 `~/.local/state/claude-rc/rc.log`。
- 用法：手机装 Claude 应用，用 mini 上登录的同一个 Claude 账号登录 → Code 页 → 环境选「Mac mini」→ 新建会话或接着已有的。
  浏览器里 https://claude.ai/code 也一样。
- 重启：`launchctl kickstart -k gui/$(id -u)/com.user.claude-rc`；
  卸载：`launchctl bootout gui/$(id -u)/com.user.claude-rc && rm ~/Library/LaunchAgents/com.user.claude-rc.plist`。
- mini 上的 Claude 登录过期（`claude auth status`）时两条路都会停，需要在 mini 上重新登录。
