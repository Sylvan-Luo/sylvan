---
name: pc-remote
description: 远程操作用户自己的 Windows 电脑（也管笔记本合盖睡着、连不上时怎么等它回来再接着做）：截屏看屏幕、点鼠标/敲键盘（pcctl），控制笔记本上已登录教学网/高顿等网站的专用 Chrome、读网页/执行 JS/网页截图（pcweb），在 GPU 台式机上跑 PowerShell（gpups）；多员工共用时的排队锁、不打扰老板（等他停手、还焦点、前台守护），平台账号占用锁（acct）、gpu 占用登记（gpulock）。用户说“看看我屏幕”“帮我点一下”“在我电脑浏览器里打开/读一下 XX 网页”“在台式机上跑”时用。
---

# pc-remote（pcctl / pcweb / gpups）

- `pcctl shot` → 看截图 → 坐标乘以打印的缩放比例 → `pcctl click X Y`（多屏时截图左上角不是屏幕原点，pcctl 会自动加回虚拟屏原点，直接传“截图坐标×缩放”即可，别自己再加减偏移；真正屏幕坐标用 `--screen`）；`pcctl type '中文'`、`pcctl key '{ENTER}'`。
- `pcweb start` 打开专用 Chrome；`pcweb tabs` / `open URL` / `text` / `eval 'JS'` / `clicktext '按钮文字'` / `shot`；`PCWEB_TAB=n` 指定标签（只限自己的）。
- `gpups '命令'` 或 `gpups <<'EOF' … EOF`：在 gpu 台式机上执行 PowerShell（跑占显存的任务前先 `gpulock claim`）。

注意：动用户正在用的窗口前先截图；发送、付款、删除、提交类按钮先问用户。需要登录的网站请用户在专用 Chrome 里自己登录，不要从 cookie 取凭证。
详细说明见 `~/tools/pc-remote/README.md`。

## 笔记本连不上时（合盖睡着、会话台窗口关了、刚醒还没连好）
- 不要停下来等用户，也不要反复重试：把 `pcwait` 放到后台运行（Bash 的 run_in_background），
  它在笔记本能连上时结束并通知你，你再接着做刚才没做完的事。`pcwait 分钟数` 设上限（默认 180 分钟）。
- 等待期间先做不需要笔记本的部分；只剩笔记本上的步骤时，告诉用户“在等笔记本连上，连上会自动继续”，然后结束这一轮。
- 笔记本合盖不会睡眠（插电 2026-11-26、电池 2026-12-07 设好）；用电池且没人用时，电量 ≤25% 或 4 小时没人用会自动休眠（计划任务「ClaudeHub省电守护」）。
- 桌面助手卡住由笔记本上的看门狗自动重启（每分钟检查；醒来后立即检查），一般 1～5 分钟内恢复，不用让用户重装。
  日志在笔记本的 %LOCALAPPDATA%\ClaudeHubWatchdog\watchdog.log。

## 多个会话同时用浏览器、鼠标键盘时（2026-12-06 起自动隔离）
- **pcweb 每个会话有自己的窗口和“当前标签”**（按 Claude 会话 id 区分，也可设 PCWEB_SESSION）。第一次用到浏览器时自动新开一个
  属于本会话的窗口；不指定标签时只操作自己的标签，绝不会拿别人的。`pcweb new` 也是新开本会话的窗口。
- 要用**已经登录好的现有页面**（教学网、高顿、BOSS 等）：`pcweb tabs` 看（标着 ★本会话 / 会话 xxx / 无主），
  再 `pcweb adopt <ID前缀>` 接管成自己的；别的会话正占着的不让接管，这时就 `pcweb new 同样的网址` 自己开一个（登录状态是共享的）。
  `pcweb mine` 只列自己的标签；用完 `pcweb close` 关掉自己的，不会关到别人的。
- **不要用 PCWEB_ID / PCWEB_TAB 去动别的会话的标签**：30 分钟内有人用过的会被拒绝（`text`/`shot` 只读，只提醒）；确需接管加 `PCWEB_FORCE=1`。
- **pcctl 是真实鼠标键盘，只有一套，同一时间只能一个会话用**：每条命令自动排队。连贯的多步操作（截图→点击→输入→发送）
  先 `pcctl lock 秒数`，做完**立刻** `pcctl unlock`，中间不会被别的会话插进来；锁超时会自动失效。

## 不打扰老板：前台守护、等他停手、还焦点、护剪贴板（2026-12-07）
- **老板在用电脑时不动前台（12-07 加急）**：pcctl 的点击/输入/按键/移动/滚轮、`pcctl lock`、wx 发送类、`pcweb front` 动手前，先等老板键鼠停手
  20 秒（`PCCTL_IDLE`），最多等 600 秒（`PCCTL_IDLE_MAX`）；**等不到默认这次不做**（`pcctl lock` 退出码 75，其他命令非 0、提示含 FGBUSY/“老板一直在用电脑”），
  过一会儿再试；确实紧急才 `PCCTL_IDLE_TIMEOUT=go`。lock 期间老板在你上一步之后又动了键鼠，下一步也先等他停手。所有这些走同一把锁。
  开始时记下他的前台窗口，`pcctl unlock` 时（单条命令则做完 15 秒后，`PCCTL_LEASE`）把焦点还回去。单条命令做完锁再留 15 秒给本会话。
  后台操作（pcweb open/text/eval/clicktext 等 CDP 操作、`pcctl shot`、`wxr`）不等、不排队。
- `pcctl type` 粘贴后把老板剪贴板里原来的文字/图片放回去；`pcctl shot` 只读，不排队、不等（截图文件名带会话号，不会互相覆盖）。
- 笔记本上的**前台守护**（`%LOCALAPPDATA%\ClaudeHubFg\guard.ps1`，pcctl/pcweb 发现它没在跑会自动拉起）：专用 Chrome 的新窗口/弹窗
  （`pcweb new`、网页 window.open、登录弹窗）在前台不是它时一出现就压到最底层；它没人点却自己跳到前台，就把焦点还回去。
  老板或员工正在专用 Chrome 里操作时不管。`pcweb front` 会等老板停手后真正调到前台，并让守护 10 分钟内不压它。
- `pcctl guard`（状态：守护在不在跑、谁在做前台操作、老板多久没动）/ `pcctl guard log` / `pcctl guard focus [N]`（每次前台切换的记录：从哪到哪、老板多久没动、是不是员工在操作——查“谁打断了老板”）/ `pcctl guard off|on`（暂停/恢复守护）。
- `pcctl held`：本会话是否占着锁（退出码），自己写的工具要动前台时：没占着就 `pcctl lock`，做完 `pcctl unlock`（wx 就是这样接的）。

## 平台账号占用锁 acct、gpu 占用登记 gpulock
- `acct use 平台 [分钟=30] --note "在做什么"` / `acct done [平台]` / `acct ls` / `acct check 平台`：同一个平台账号（闲鱼、BOSS、猎聘、小红书、
  某校邮箱…）同一时间只让一个员工做写操作（发消息、投递、发布、改资料）。被占就失败并告诉你是谁、在做什么。只读不用占。
- `gpulock claim 任务名 [小时=6] [--mem MB] [--note …] [--share | --cpu]` / `gpulock release` / `gpulock status`：gpu 台式机的显存同一时间一个大任务。
  不写 --share/--cpu = 独占显卡；`--share --mem 估计MB`：小任务共享，合计 ≤ 3500 MB 才放行；
  **`--cpu`：纯 CPU 任务（不用显卡）**，不算显存、不挡任何人，也不被显卡任务挡——在台式机上跑纯 CPU 的长任务就用它登记，别按独占登记占住显卡。
  `gpups` 要跑 python/训练而别人占着时会提醒。

## 标签收纳（必读 browser-tidy 技能）
**pin / unpin / close 一律用 ID 前缀**（`pcweb tabs` 里花括号那 8 位），不要用序号——序号随标签增减会变，对错了会动到别人的标签。用纯序号时会回显它指的 ID 和标题；指到别的会话的标签、或已被别人 pin 的，直接拒绝（`PCWEB_FORCE=1` 才强制）。每次改保留标记都记进笔记本 `%LOCALAPPDATA%\ClaudeChrome\sess\pins.log`（时间、谁、操作、ID、原备注→新备注），误取消了能查回原备注。
换网址用 `pcweb open`，少用 `new`；浏览器的活干完执行 `pcweb done`；要留的页面 `pcweb pin 序号 "备注"`（用户要留加 `--user`）。闲置 3 小时的会话标签会被自动回收。
