---
name: pc-remote
description: 远程操作用户自己的 Windows 电脑（也管笔记本合盖睡着、连不上时怎么等它回来再接着做）：截屏看屏幕、点鼠标/敲键盘（pcctl），控制笔记本上已登录教学网/高顿等网站的专用 Chrome、读网页/执行 JS/网页截图（pcweb），在 GPU 台式机上跑 PowerShell（gpups）。用户说“看看我屏幕”“帮我点一下”“在我电脑浏览器里打开/读一下 XX 网页”“在台式机上跑”时用。
---

# pc-remote（pcctl / pcweb / gpups）

- `pcctl shot` → 看截图 → 坐标乘以打印的缩放比例 → `pcctl click X Y`；`pcctl type '中文'`、`pcctl key '{ENTER}'`。
- `pcweb start` 打开专用 Chrome；`pcweb tabs` / `open URL` / `text` / `eval 'JS'` / `clicktext '按钮文字'` / `shot`；`PCWEB_TAB=n` 指定标签。
- `gpups '命令'` 或 `gpups <<'EOF' … EOF`：在 gpu 台式机上执行 PowerShell。

注意：动用户正在用的窗口前先截图；发送、付款、删除、提交类按钮先问用户。需要登录的网站请用户在专用 Chrome 里自己登录，不要从 cookie 取凭证。
详细说明见 `~/tools/pc-remote/README.md`。

## 笔记本连不上时（合盖睡着、会话台窗口关了、刚醒还没连好）
- 不要停下来等用户，也不要反复重试：把 `pcwait` 放到后台运行（Bash 的 run_in_background），
  它在笔记本能连上时结束并通知你，你再接着做刚才没做完的事。`pcwait 分钟数` 设上限（默认 180 分钟）。
- 等待期间先做不需要笔记本的部分；只剩笔记本上的步骤时，告诉用户“在等笔记本连上，连上会自动继续”，然后结束这一轮。
- 笔记本插着电源时合盖不会睡眠（已设好）；用电池时合盖仍会睡眠。
- 桌面助手卡住由笔记本上的看门狗自动重启（每分钟检查；醒来后立即检查），一般 1～5 分钟内恢复，不用让用户重装。
  日志在笔记本的 %LOCALAPPDATA%\ClaudeHubWatchdog\watchdog.log。

## 多个会话同时用浏览器、鼠标键盘时（2026-12-06 起自动隔离）
- **pcweb 每个会话有自己的窗口和“当前标签”**（按 Claude 会话 id 区分，也可设 PCWEB_SESSION）。第一次用到浏览器时自动新开一个
  属于本会话的窗口；不指定标签时只操作自己的标签，绝不会拿别人的。`pcweb new` 也是新开本会话的窗口。
- 要用**已经登录好的现有页面**（教学网、高顿、BOSS 等）：`pcweb tabs` 看（标着 ★本会话 / 会话 xxx / 无主），
  再 `pcweb adopt <ID前缀>` 接管成自己的；别的会话正占着的不让接管，这时就 `pcweb new 同样的网址` 自己开一个（登录状态是共享的）。
  `pcweb mine` 只列自己的标签；用完 `pcweb close` 关掉自己的，不会关到别人的。
- **pcctl 是真实鼠标键盘，只有一套，同一时间只能一个会话用**：每条命令自动排队。连贯的多步操作（截图→点击→输入→发送）
  先 `pcctl lock 秒数`，做完 `pcctl unlock`，中间不会被别的会话插进来；锁超时会自动失效。

## 标签收纳（必读 browser-tidy 技能）
换网址用 `pcweb open`，少用 `new`；浏览器的活干完执行 `pcweb done`；要留的页面 `pcweb pin 序号 "备注"`（用户要留加 `--user`）。闲置 3 小时的会话标签会被自动回收。
