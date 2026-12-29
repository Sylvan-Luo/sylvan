# pc-remote

从 mini 远程操作用户自己的电脑：看屏幕、点鼠标敲键盘、控制一个专用 Chrome、在 GPU 台式机上跑 PowerShell。
三个命令都是 zsh 脚本，经 ClaudeHub 的 `tsx sh mac`（笔记本）或 `ssh gpu`（台式机）在对方电脑上执行，
对方电脑不用装任何常驻程序（只要命令窗口 / 桌面助手开着）。

## 用法

```
pcctl shot [宽度=1280]      # 截全屏，打印本地 png 路径和缩放比例（点之前把截图坐标乘以比例）
pcctl click X Y | dclick X Y | rclick X Y | move X Y
pcctl scroll N              # 正数向上
pcctl type '文字'           # 经剪贴板粘贴，支持中文
pcctl key '^l'              # SendKeys 语法：^=Ctrl %=Alt +=Shift {ENTER} {TAB} {ESC}

pcweb start [url]           # 启动专用 Chrome（%LOCALAPPDATA%\ClaudeChrome，调试端口 9222 只监听本机）
pcweb tabs | open URL | new URL | close
pcweb text                  # 当前页正文（前 2 万字）
pcweb eval 'JS'             # 在当前页执行 JS 并返回结果
pcweb clicktext '文字'      # 用真实鼠标事件点文字完全相同的元素
pcweb shot                  # 网页截图（窗口不用在前台）
PCWEB_TAB=n pcweb …         # 指定第 n 个标签

gpups '命令'                # 在 gpu 台式机上执行 PowerShell（也可从标准输入读多行脚本）

pcwait [分钟=180]           # 等笔记本能连上（合盖睡着、断线时），连上返回 0；放后台运行，结束时接着做
```

环境变量：`PCCTL_HOST`（默认 `mac`，即当前窗口那台电脑）、`PCCTL_DIR`（截图存放，默认 `~/.cache/pcctl`）。

## 依赖和前提
- 用户的 Windows 电脑在安装 ClaudeHub 时选了「允许执行命令」，命令窗口开着。
- `pcweb` 用一个专用 Chrome 配置（用户日常的 Chrome 配置在 Chrome 136+ 不能开调试端口）；要登录的网站让用户在专用窗口里登录一次。
- `gpups` 需要 `~/.ssh/config` 里有 `gpu` 别名。
- 命令装在 `~/.local/bin/`，是指向这里的软链接。

## 注意
- 操作用户正在用的窗口之前先截图确认；点「发送 / 付款 / 删除 / 提交」之类按钮前先问用户。
- 不从 cookie 取登录凭证自己调网站接口，一律在页面里操作。

## 笔记本睡眠与断线（2026-11-26）
- 笔记本电源设置：插电时合盖“不采取任何操作”（只关屏幕，继续运行）；电池时合盖仍睡眠。插电时本来就不会自动睡眠。
- 笔记本上的计划任务「ClaudeHub助手看门狗」每分钟按正式协议 PING 桌面助手（127.0.0.1:47219）：没在监听就启动
  ClaudeHub-Agent；连续 4 次不回答就核对确是 claudehub-agent.ps1 后结束并重启。「ClaudeHub助手看门狗-唤醒」在系统从睡眠
  醒来时（Power-Troubleshooter 1 / Kernel-Power 107、507）触发，15 秒后连查两次，不回答就立即重启。
  脚本和日志：%LOCALAPPDATA%\ClaudeHubWatchdog\（watchdog.ps1、on-resume.ps1、watchdog.log）。
- 会话里经笔记本的操作失败时，后台跑 `pcwait`，连上后自动接着做。
- 会话台连接改为笔记本计划任务「ClaudeHub会话台连接」（tunnel.ps1，登录自启、断线自动重连，源文件在 ~/claude-ui/launcher/），
  不再依赖一个开着的命令窗口。

## 多会话隔离（2026-12-06）
- pcweb：每个会话一个专属窗口和自己的“当前标签”（笔记本上 %LOCALAPPDATA%\ClaudeChrome\sess\<会话>.cur/.own 记录归属），
  `tabs` 标归属，`adopt` 接管无主标签，`mine` 列自己的；不指定标签时不再默认拿第一个标签（那会抢别人的页面）。
- pcctl：mini 上的锁文件 ~/.cache/pcctl-screen.lock（"会话 到期时间"），每条命令自动排队，多步操作用 `lock`/`unlock`。

## 标签收纳（2026-12-06，技能 browser-tidy）
- `pcweb done`：本会话用完浏览器，关掉自己所有没保留的标签；`pcweb pin [序号|ID前缀] [备注] [--user]` / `unpin` / `pins`。
- `pcweb tidy [--unowned] [--dry]`：回收闲置超过 `PCWEB_IDLE_H`（默认 3）小时的会话的标签和无主空白页；`--unowned` 连无主标签一起关（先问用户）。
- 自动：每次调用前 `Pre` 记活跃时间（sess\<会话>.last）、按 openerId 把弹出的标签归给开它的会话、10 分钟一次自动回收；
  `new` 后本会话未保留标签超过 `PCWEB_MAX`（默认 3）关最旧的；SessionEnd 钩子 `pcweb-end` 在会话结束时后台 `done`
  （mini 上 ~/.cache/pcctl/sess/<会话> 是“用过 pcweb”的记号，日志 ~/.cache/pcctl/sessionend.log）。
- 不关：pins.tsv 里标记保留的、keepsites.txt 每个网站留一个（默认教学网）、最后一个标签。

## 资源隔离：不打扰老板、员工之间不抢（2026-12-07，后勤 · 资源隔离）
起因：员工 b592 `pcweb new 闲鱼` 开的新窗口落在 Z 序第二层（只在老板前台窗口之下、盖住其他所有窗口），30 秒后另一个员工按坐标点微信，
点进了闲鱼登录框。实测 `Target.createTarget`（不管 background 与否）都不会抢到 Windows 前台，但会盖在别的窗口上面；网页 window.open 的弹窗同理。

- **前台守护** `win/guard.ps1` → `win/fg.cs` 的 `FgGuard`（事件驱动：SetWinEventHook 前台切换/窗口显示，几乎不占 CPU）。笔记本上部署在
  `%LOCALAPPDATA%\ClaudeHubFg\`，pcctl 每次运行按内容哈希自动推送（.ps1 加 BOM）、写 guard.restart 让旧进程退出；
  pcctl/pcweb 每次运行 `EnsureGuard`（心跳 guard.hb 超过 20 秒没更新就经 guard.vbs + WMI Win32_Process.Create 拉起，不随 tsx sh 结束）。
  规则：专用 Chrome（命令行含 ClaudeChrome 的 chrome.exe）新显示的无 owner、非工具窗口，前台不是专用 Chrome 时压到 HWND_BOTTOM（0.6 秒后再压一次）；
  前台从非专用 Chrome 切到专用 Chrome、且 0.8 秒内无键鼠输入 → 还给原窗口并压底层；`allow.txt`（pcweb front 写）里的窗口到期前不管；
  `episode.txt` 到期且老板 1 秒没动 → 把焦点还给记下的窗口。日志 guard.log；`guard.off` 暂停；`guard.debug` 记录每次前台切换。
- **pcctl 前台片段**（`win/fglib.ps1`）：`FgBegin`（新片段先等 `[Fg]::Idle()` ≥ PCCTL_IDLE 秒，记下前台窗口）/ `FgLease`（单条命令做完留 15 秒）/
  `FgEnd`（unlock 立即还焦点）。还焦点 `Fg.Restore`：SetForegroundWindow → AttachThreadInput → 最后才按一下 F24。
  mini 端锁文件 `~/.cache/pcctl-screen.lock` 照旧；单条命令做完写 “会话 现在+15s” 作为租约。
- `pcctl type`、wx 的 set_clip/sendfile：先存老板剪贴板（文字/图片/HTML/文件列表），用完放回去。
- `pcweb`：新窗口 `background:true`；`PCWEB_ID/PCWEB_TAB` 指到别的会话 30 分钟内用过的标签会被拒绝（`PCWEB_RO` 的 text/shot 只提醒；`PCWEB_FORCE=1` 强制）；
  `front` 先 Page.bringToFront，再找到所在窗口、等老板停手 2 秒、真正调到前台，写 allow.txt 10 分钟。截图文件名带会话号和进程号。
- `wx`（~/tools/wechat/wx）：send/sendfile/addfriend/read/show/hide 外面套 `pcctl held || pcctl lock … ; pcctl unlock`；
  笔记本 wxagent 的自动“从托盘打开微信”在有员工前台片段时不动。
- `acct`：平台账号占用锁，登记 `~/.local/state/acct/claims.json`（flock），默认 30 分钟到期，显示占用者的会话名（custom-title）。
- `gpulock`：gpu 占用登记 `~/.local/state/gpulock/claims.json`，`--share --mem` 合计 ≤ 3500 MB 才允许同时跑；`--cpu` 登记纯 CPU 任务（不算显存、不挡人也不被挡；12-28）；不写 --share/--cpu 仍是独占；测试用 `GPULOCK_DB=临时文件`；`gpups` 跑 python/训练且别人占着时提醒。
- 已知限制：桌面助手同一时间最多 8 条 tsx 命令、笔记本 CPU 常满（12-07 实测 100%、可用内存 0.5 GB）→ 每条 tsx 命令十几到几十秒；
  pku-homework 的 cdp.ps1 和 ~/data/cfa/topdf.sh 用 `/json/new` 在“最近的窗口”里开标签（会切换那个窗口当前显示的标签，不影响 CDP 操作）。

### 老板在用电脑时不动前台（12-07 加急）
- 默认 `PCCTL_IDLE=20` 秒、`PCCTL_IDLE_MAX=600` 秒；超时 `PCCTL_IDLE_TIMEOUT=fail`（默认，抛 FGBUSY，不动手；`pcctl lock` 退出码 75）/ `go`（照常做）。
- 中途检查：每条 pcctl 动作后 `FgMark` 把系统时钟写进 inject.txt；下一步 `FgBegin` 用 `Fg.InputSince(mark,300ms)` 判断老板在我们之后有没有动过键鼠，动过就再等。
  wx 自己注入完（已占锁的情况）调 `pcctl mark`。`pcctl lock` 等待期间 mini 锁按 N+IDLE_MAX+60 秒占着，拿到后改回 N 秒。
- `pcweb front` 先 `pcctl lock 60`（等老板停手），调到前台后 `pcctl unlock --keep`（不还焦点）。wxagent 自动从托盘打开微信要求空闲 20 秒（config.json `reopen_idle`）。
- 守护新增 `focus.log`：每次前台切换一行（时间、idle、员工前台操作中/专用Chrome/无输入被切(嫌疑)/有输入、注入几秒前、进程「标题」→ 进程「标题」）；`pcctl guard focus [N]`。
- toast.ps1（会话台通知）是 WinRT ToastNotificationManager，不建窗口、不抢焦点。

### pin/unpin/close 防误操作（12-07，工单 a5bec26e）
- 纯序号（1–3 位数字）指标签时 `IdxCheck` 回显 ID 和标题；是别的会话的、或已被别人 pin 的 → 拒绝，提示改用 ID 前缀（PCWEB_FORCE=1 强制）。
  `PCWEB_TAB=n pcweb close` 同样规则。
- `PinLog`：pin / unpin / close 有保留标记的 / Prune 发现标签已关而删掉保留，各记一行到笔记本 `%LOCALAPPDATA%\ClaudeChrome\sess\pins.log`
  （时间、会话、操作、标签ID、标题、原: 谁: 备注、新: 谁: 备注）。
