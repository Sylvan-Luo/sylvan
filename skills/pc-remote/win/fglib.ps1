# fglib.ps1 — 前台操作的公共函数（pcctl / pcweb 每次在笔记本上执行时先 . 引入）
#   FgBegin 会话 秒数    开始/延续一段“前台操作”：新开始时先等老板停手（键鼠空闲 PCCTL_IDLE=20 秒，最多等 PCCTL_IDLE_MAX=600 秒，等不到默认不动手），
#                        记下他当前的前台窗口；后续步骤若老板在我们上一步之后动过键鼠，也先等他停手
#   FgMark               记下“我们刚注入完键鼠”的时刻（每条 pcctl 动作之后）
#   FgLease 会话 秒数    单条命令做完：这段操作再保留几秒（同一会话接着发命令不算新开始），到期由 guard 把焦点还回去
#   FgEnd 会话           立即结束：把焦点还给开始时记下的窗口
#   EnsureGuard          确保前台守护 guard.ps1 在运行（没在跑就以独立进程启动）
$FGD = "$env:LOCALAPPDATA\ClaudeHubFg"
$FGV = 'v7'     # 改了 fg.cs 就把版本号加一（dll 按版本缓存）
function FgLoad { if (-not ('Fg' -as [type])) {   # 需要时才加载（pcweb 平时只用 EnsureGuard，不加载）
  $dll = "$FGD\fg_$FGV.dll"
  if (-not (Test-Path $dll)) { Add-Type -Path "$FGD\fg.cs" -ReferencedAssemblies System.Management -OutputAssembly $dll -OutputType Library }
  Add-Type -Path $dll } }
$FGEP = "$FGD\episode.txt"     # 一行：会话<TAB>老板原来的前台窗口句柄<TAB>到期(unix 秒)
function FgNow { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
function FgRead { if (Test-Path $FGEP) { $a = (Get-Content $FGEP -Raw).Trim() -split "`t"; if ($a.Count -ge 3) { return [pscustomobject]@{ sess = $a[0]; prev = [long]$a[1]; until = [long]$a[2] } } }; $null }
function FgWrite($s, $p, $u) { [IO.File]::WriteAllText($FGEP, "$s`t$p`t$u") }
function FgDesc($h) { FgLoad; if (-not $h) { return '无' }; $t = [Fg]::Title($h); if ($t.Length -gt 40) { $t = $t.Substring(0, 40) }; "$t" }
function FgGiveBack($ep) { FgLoad;
  if (-not $ep -or -not [Fg]::Alive($ep.prev)) { return '' }
  if ([Fg]::Get() -eq $ep.prev) { return '' }
  if ([Fg]::Restore($ep.prev)) { "已把焦点还给：$(FgDesc $ep.prev)" } else { "没能把焦点还给：$(FgDesc $ep.prev)" }
}
# 等老板停手：键鼠空闲 PCCTL_IDLE（默认 20）秒。最多等 PCCTL_IDLE_MAX（默认 600）秒；
# 等不到：PCCTL_IDLE_TIMEOUT=fail（默认）→ 抛错，这次不动手（pcctl 退出码 75）；=go → 照常操作
function FgWaitIdle($why) { FgLoad
  $need = [double]$(if ($env:PCCTL_IDLE) { $env:PCCTL_IDLE } else { 20 }); $max = [double]$(if ($env:PCCTL_IDLE_MAX) { $env:PCCTL_IDLE_MAX } else { 600 })
  if ([Fg]::Idle() -ge $need) { return }
  [Console]::Error.WriteLine("[前台] 老板正在用电脑（$([math]::Round([Fg]::Idle(),1)) 秒前有键鼠输入）$why，等他停手 $need 秒再操作（最多等 $max 秒）…")
  $t0 = Get-Date
  while ([Fg]::Idle() -lt $need) {
    if (((Get-Date) - $t0).TotalSeconds -ge $max) {
      if ($env:PCCTL_IDLE_TIMEOUT -eq 'go') { [Console]::Error.WriteLine('[前台] 等不到老板停手，按 PCCTL_IDLE_TIMEOUT=go 照常操作'); return }
      throw "FGBUSY 老板一直在用电脑（等了 $max 秒），这次没有动手，过一会儿再试"
    }
    Start-Sleep -Milliseconds 500
  }
  [Console]::Error.WriteLine("[前台] 老板停手了（等了 $([int]((Get-Date)-$t0).TotalSeconds) 秒），开始操作")
}
$FGMK = "$FGD\inject.txt"     # 我们最后一次注入键鼠后的系统时钟（毫秒）
function FgMark { FgLoad; [IO.File]::WriteAllText($FGMK, [string][Fg]::Tick()) }
function FgBegin($sess, $ttl) { FgLoad
  $now = FgNow; $ep = FgRead
  if ($ep -and $ep.sess -eq $sess -and $now -lt $ep.until) {
    # 同一段操作的后续步骤：我们上一步之后老板又动了键鼠 → 先等他停手
    $mk = 0; if (Test-Path $FGMK) { $mk = [uint32](Get-Content $FGMK -Raw).Trim() }
    if ($mk -and [Fg]::InputSince($mk, 300)) { FgWaitIdle '（在你上一步之后他又动了）' }
    FgWrite $sess $ep.prev ([math]::Max($ep.until, (FgNow) + $ttl)); return
  }
  $prev = 0
  if ($ep) {
    if ($now -ge $ep.until) { $m = FgGiveBack $ep; if ($m) { [Console]::Error.WriteLine("[前台] 上一段操作结束，$m") } }
    else { $prev = $ep.prev }     # 别的会话的操作还没到期（不经 pcctl 排队的情况）：沿用它记下的老板窗口
  }
  $idle0 = [Fg]::Idle(); $t0 = Get-Date
  FgWaitIdle ''
  if (-not $prev) { $prev = [Fg]::Get() }
  # 给 focus.log 记一行“员工前台操作开始”：开始时老板空闲了几秒、为此等了几秒、当时前台是什么（之后员工自己的注入会把 idle 清零，看不出有没有打断老板）
  try { [IO.File]::AppendAllText("$FGD\focus.log", ((Get-Date).ToString('MM-dd HH:mm:ss.f') + "`tidle=" + $idle0.ToString('0.0') + "`t员工前台操作开始($sess)`t等了" + [int]((Get-Date) - $t0).TotalSeconds + "秒`t老板前台「" + (FgDesc $prev) + "」`r`n"), (New-Object Text.UTF8Encoding $false)) } catch {}
  FgWrite $sess $prev ((FgNow) + $ttl); FgMark
}
function FgLease($sess, $sec) { $ep = FgRead; if ($ep -and $ep.sess -eq $sess) { FgWrite $sess $ep.prev ((FgNow) + $sec) } }
function FgDrop($sess) { $ep = FgRead; if ($ep -and $ep.sess -eq $sess) { Remove-Item $FGEP -ErrorAction SilentlyContinue } }   # 结束但不还焦点（pcweb front 用）
function FgEnd($sess) { FgLoad; $ep = FgRead; if (-not $ep) { return }; if ($ep.sess -ne $sess -and (FgNow) -lt $ep.until) { return }
  $m = FgGiveBack $ep; Remove-Item $FGEP -ErrorAction SilentlyContinue; if ($m) { [Console]::Error.WriteLine("[前台] $m") } }
function EnsureGuard {
  $hb = "$FGD\guard.hb"
  if ((Test-Path $hb) -and ((Get-Date) - (Get-Item $hb).LastWriteTime).TotalSeconds -lt 20) { return }
  # 独立进程（tsx sh 结束时不会被连带结束）
  # 12-10：WMI 刚开机/忙时可能卡很久，限 10 秒，别占着笔记本命令位
  Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = "wscript.exe `"$FGD\guard.vbs`"" } -OperationTimeoutSec 10 | Out-Null
}
# pcweb front：把专用 Chrome 里标题为 $title 的标签所在窗口真正调到前台（先等老板停手），并告诉守护进程 $sec 秒内别把它压回去
function FgFront($title, $sec) { FgLoad;
  $pids = [uint32[]]@(Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" | Where-Object { $_.CommandLine -like '*ClaudeChrome*' } | ForEach-Object { $_.ProcessId })
  $h = 0; for ($i = 0; $i -lt 10 -and -not $h; $i++) { $h = [Fg]::FindByTitle($pids, $title); if (-not $h) { Start-Sleep -Milliseconds 300 } }
  if (-not $h) { return '没找到这个标签所在的窗口（标签已切到所在窗口最前，但窗口没能调到前台）' }
  [IO.File]::WriteAllText("$FGD\allow.txt", "$h`t$((FgNow) + $sec)")
  try { FgWaitIdle '（要把网页调到前台给他看）' } catch { return '老板一直在用电脑，没有调到前台（标签已是所在窗口的当前页；靠 boss ask 通知他）' }   # 老板正在打字就等他停，免得字打进登录框
  if ([Fg]::Restore($h)) { '窗口已调到前台' } else { '窗口没能调到前台（Windows 限制），任务栏会闪烁提示' }
}
