# guard.ps1 — 前台守护（笔记本上常驻；pcctl/pcweb 发现它没在跑就经 guard.vbs 自动拉起，单实例）
# 逻辑在 fg.cs 的 FgGuard（事件驱动：窗口显示/前台切换时才动，几乎不占 CPU）：
# 1) 专用 Chrome（ClaudeChrome，员工用的浏览器）不许打扰老板：
#    - 它新显示的窗口/弹窗（pcweb new、网页 window.open、登录弹窗…）在前台不是它时压到最底层，不挡老板、不挡别的员工按坐标点的窗口；
#    - 它在没人点它（最近 0.8 秒没有键鼠输入）时自己跳到前台，就把焦点还给原来的窗口并压到底层。
#    老板/员工正在专用 Chrome 里操作时（前台本来就是它）不管。
# 2) 员工的前台操作（pcctl，episode.txt 见 fglib.ps1）到期、老板 1 秒没动时，把焦点还给开始时记下的老板窗口。
# 日志 guard.log；心跳 guard.hb；暂停：同目录建 guard.off（pcctl guard off/on）；guard.restart：让它退出换新版。
$D = "$env:LOCALAPPDATA\ClaudeHubFg"
$mtx = New-Object Threading.Mutex($false, 'Local\ClaudeHubFgGuard')
$got = $false; try { $got = $mtx.WaitOne(4000) } catch [Threading.AbandonedMutexException] { $got = $true }
if (-not $got) { exit }
Remove-Item "$D\guard.restart" -ErrorAction SilentlyContinue
. "$D\fglib.ps1"; FgLoad
[FgGuard]::Run($D)
try { $mtx.ReleaseMutex() } catch {}
