# fsagent.ps1 — 读飞书桌面版（老板笔记本，已登录）的会话列表和群消息：只用 UI Automation 读无障碍树，不动鼠标键盘、不抢前台、
# 不碰剪贴板，不读飞书本地数据/token/cookie，不调飞书接口。由 mini 上的 ~/tools/feishu/fs 调用。
# 用法: fsagent.ps1 chats [N] | tenants | read <名字b64> [N] [<组织b64>] | send <名字b64> <文字b64> <dry|send> [<组织b64>]
# send 会把飞书调到前台、往输入框写字（PostMessageW 逐字，不用剪贴板），只能在 mini 上 fs send 拿到的 pcctl 前台锁里跑。
param([string]$Cmd = 'chats', [string]$A1 = '', [string]$A2 = '', [string]$A3 = '', [string]$A4 = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
if (-not ('FsW' -as [type])) { Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text; using System.Collections.Generic;
public class FsW {
  public delegate bool EP(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EP f, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object o);
  [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint t, out IntPtr r);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [StructLayout(LayoutKind.Sequential)] struct LII { public uint cb; public uint t; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII l);
  public static double Idle() { LII l = new LII(); l.cb = 8; GetLastInputInfo(ref l); return unchecked((uint)Environment.TickCount - l.t) / 1000.0; }
  // 让 Chromium/Electron 打开网页的无障碍树（和读屏软件访问时一样），否则网页区域在 UIA 里是空的
  public static int Wake(IntPtr top) {
    var hs = new List<IntPtr>();
    EnumChildWindows(top, (h, l) => { var s = new StringBuilder(64); GetClassName(h, s, 64); if (s.ToString() == "Chrome_RenderWidgetHostHWND") hs.Add(h); return true; }, IntPtr.Zero);
    var iid = new Guid("618736e0-3c3d-11cf-810c-00aa00389b71");
    foreach (var h in hs) { IntPtr r; SendMessageTimeout(h, 0x3D, IntPtr.Zero, new IntPtr(1), 2, 1000, out r); object o; AccessibleObjectFromWindow(h, 0xFFFFFFFC, ref iid, out o); }
    return hs.Count;
  }
}
"@ }
$AE = [Windows.Automation.AutomationElement]
function Out($o) { $o | ConvertTo-Json -Depth 6 -Compress; exit 0 }
function Fail($m) { Out @{ ok = $false; msg = $m } }
function B64($s) { if ($s) { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)) } else { '' } }
function Cond($prop, $val) { New-Object Windows.Automation.PropertyCondition($prop, $val) }
$ZW = [string][char]0x200b
function ByCls($e, $prefix, [switch]$All) { $r = @($e.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ClassName -like ($prefix + '*') }); if ($All) { return $r }; $r | select -First 1 }
function Texts($e) { @($e.FindAll('Descendants', (Cond $AE::ControlTypeProperty ([Windows.Automation.ControlType]::Text))) | % { $_.Current.Name } | ? { $_ -and $_.Trim() -and $_ -ne $ZW } | % { $_.Trim() }) }

$pids = @(Get-Process Feishu -ErrorAction SilentlyContinue | % Id)
if (-not $pids) { Fail '飞书没在运行（笔记本上没打开飞书）' }
$win = $AE::RootElement.FindAll('Children', [Windows.Automation.Condition]::TrueCondition) | ? { $pids -contains $_.Current.ProcessId -and $_.Current.ClassName -eq 'Chrome_WidgetWin_1' -and $_.Current.Name -match '^(飞书|Feishu|Lark)$' } | select -First 1
if (-not $win) { Fail '没找到飞书主窗口（可能被关到托盘了：请在托盘点开飞书，最小化没关系）' }
$hw = [IntPtr]$win.Current.NativeWindowHandle
[void][FsW]::Wake($hw)
function Docs { @($win.FindAll('Descendants', (Cond $AE::ControlTypeProperty ([Windows.Automation.ControlType]::Document)))) }
function DocNamed($n) { for ($i = 0; $i -lt 15; $i++) { $d = Docs | ? { $_.Current.Name -eq $n } | select -First 1; if ($d) { return $d }; Start-Sleep -Milliseconds 300; [void][FsW]::Wake($hw) }; $null }
function Cards { $m = DocNamed 'messenger'; if (-not $m) { return @() }; @($m.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ClassName -like 'a11y_feed_card_item*' }) }
function CardInfo($c) { $t = @(Texts $c); $unread = 0; while ($t.Count -gt 1 -and $t[0] -match '^\d+\+?$') { $unread = $t[0]; $t = @($t | select -Skip 1) }; $tags = @('外部', '官方', '机器人', '智能体', '全员', '部门', '话题'); $name = if ($t.Count) { $t[0] } else { '' }
  $rest = @($t | select -Skip 1 | ? { $tags -notcontains $_ }); $time = ($rest | ? { $_ -match '^(\d{1,2}:\d{2}|昨天|星期.|周.|\d{1,2}月\d{1,2}日|\d{4}年\d{1,2}月\d{1,2}日)$' } | select -First 1)
  [ordered]@{ name = $name; unread = $unread; tags = @($t | select -Skip 1 | ? { $tags -contains $_ }); time = $time; preview = (($rest | ? { $_ -ne $time }) -join ' ') } }
function Tenants { @($win.FindAll('Descendants', (Cond $AE::ControlTypeProperty ([Windows.Automation.ControlType]::MenuBar))) | ? { $_.Current.ClassName -eq 'TenantBarView' -or $_.Current.Name -eq 'TenantBarView' } | % { $_.FindAll('Children', [Windows.Automation.Condition]::TrueCondition) } | ? { $_.Current.Name -and $_.Current.Name -ne '登录更多账号' }) }
function CurChat { $d = Docs | ? { $_.Current.Name -eq 'messenger-chat' } | select -First 1
  if ($d) { $t = ByCls $d 'chatWindow_chatName'; $n = if ($t) { (Texts $t) -join '' } else { '' }; if (-not $n) { $n = @(Texts $d)[0] }; return ($n -replace '\s', '') }
  $o = Docs | ? { $_.Current.Name -match '^和(.+)的对话 - ' } | select -First 1; if ($o) { return ($Matches[1] -replace '\s', '') }   # 豆包工作等在单独区域打开的会话
  '' }
# 会切换飞书界面（打开会话 / 换组织）之前：老板正在用飞书就不动（他正看着的界面会被换掉）
$script:NoGuard = $false
function GuardView {
  if ($script:NoGuard) { return }
  $fg = [FsW]::GetForegroundWindow(); $isFs = $false
  try { $e = $AE::FromHandle($fg); $isFs = $pids -contains $e.Current.ProcessId } catch {}
  if ($isFs -and [FsW]::Idle() -lt 60) { Fail ('老板正在用飞书（飞书在前台、' + [int][FsW]::Idle() + ' 秒前有键鼠输入），这次不切换会话，过一会儿再读') } }
function Invoke1($e) { $e.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() }
function Fp { ((Cards | select -First 5 | % { (CardInfo $_).name }) -join '|') }
# 切到组织 $t：返回切换前会话列表的“指纹”（前 5 个会话名），切回时靠它认出原来的组织（组织栏的顺序不代表当前组织，12-21 实测）
function SwitchTenant($t) {
  $names = @(Tenants | % { $_.Current.Name })
  $tb = Tenants | ? { $_.Current.Name -eq $t } | select -First 1
  if (-not $tb) { Fail ('没有叫「' + $t + '」的组织；底部组织栏里有：' + ($names -join '、')) }
  $fp = Fp
  GuardView; Invoke1 $tb
  for ($i = 0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 500; [void][FsW]::Wake($hw); $f2 = Fp; if ($f2 -and $f2 -ne $fp) { break } }
  if ((Fp) -eq $fp) { return '' }        # 列表没变：本来就在这个组织
  return $fp
}
# 切回指纹为 $fp 的组织：依次试其他组织，会话列表对上指纹为止。返回切回的组织名，没对上返回 ''
function RestoreTenant($fp, $t) { if (-not $fp) { return '(没切换)' }
  foreach ($tb in @(Tenants | ? { $_.Current.Name -ne $t })) { $n = $tb.Current.Name; Invoke1 $tb
    for ($i = 0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 500; [void][FsW]::Wake($hw); if ((Fp) -eq $fp) { return $n } } }
  '' }

switch ($Cmd) {
  'tenants' { Out @{ ok = $true; tenants = @(Tenants | % { $_.Current.Name }) } }
  'chats' {
    $n = if ($A1) { [int]$A1 } else { 30 }; $tenant = (B64 $A2).Trim(); $prevT = ''
    if ($tenant) { $prevT = SwitchTenant $tenant }
    $cs = Cards; $res = [ordered]@{ ok = [bool]$cs.Count; tenant = $tenant; current_chat = (CurChat); chats = @($cs | select -First $n | % { CardInfo $_ }) }
    if (-not $cs.Count) { $res.msg = '会话列表读不到（飞书的“消息”页没打开？）' }
    if ($prevT) { $r2 = RestoreTenant $prevT $tenant; $res.restored_tenant = $(if ($r2) { $r2 } else { '没能切回原来的组织（会话列表对不上），请看一眼飞书' }) }
    Out $res
  }
  'read' {
    $name = (B64 $A1).Trim(); $n = if ($A2) { [int]$A2 } else { 20 }; $tenant = (B64 $A3).Trim()
    if (-not $name) { Fail '要给群名/会话名' }
    $prevChat = CurChat; $switched = $false
    $prevT = ''
    $card = Cards | ? { (CardInfo $_).name -eq $name } | select -First 1
    if (-not $card -and $tenant) { $prevT = SwitchTenant $tenant; $switched = [bool]$prevT; if ($switched) { $prevChat = '' }; $card = Cards | ? { (CardInfo $_).name -eq $name } | select -First 1 }
    if (-not $card) { if ($switched) { [void](RestoreTenant $prevT $tenant) }; Fail ('会话列表里没有名字一字不差的「' + $name + '」（只认列表里已加载的会话；不在当前组织就加 --tenant 组织名）') }
    $already = ($prevChat -eq ($name -replace '\s', ''))
    if (-not $already) { GuardView; Invoke1 $card; Start-Sleep 1.5 }
    $chat = DocNamed 'messenger-chat'
    if (-not $chat) { if ($switched) { [void](RestoreTenant $prevT $tenant) }; Fail '打开会话后读不到消息区' }
    $title = CurChat
    if ($title -ne ($name -replace '\s', '')) { if ($switched) { [void](RestoreTenant $prevT $tenant) }; Fail ('打开的会话标题是「' + $title + '」，和「' + $name + '」对不上，已停止') }
    $items = @($chat.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ClassName -like 'NewMessageContextMenuTrigger*' })
    $msgs = New-Object Collections.Generic.List[object]; $last = ''
    foreach ($it in $items) {
      $sn = ByCls $it 'message-info-name'
      $sender = if ($sn) { ((Texts $sn) -join '') } else { '' }
      if (-not $sender) {   # 发送人名字有时在消息块外层（同一人连发时只显示一次）
        $tw = [Windows.Automation.TreeWalker]::ControlViewWalker; $pp = $tw.GetParent($it)
        for ($k = 0; $k -lt 3 -and $pp -and -not $sender; $k++) { $s2 = ByCls $pp 'message-info-name'; if ($s2) { $sender = ((Texts $s2) -join '') }; $pp = $tw.GetParent($pp) }
      }
      if (-not $sender) { $sender = $last } else { $last = $sender }
      $t = @(Texts $it | ? { $_ -ne $sender })
      $time = $t | ? { $_ -match '^\d{1,2}:\d{2}$' } | select -First 1
      $msgs.Add([ordered]@{ id = $it.Current.AutomationId; sender = $sender; time = $time; text = (($t | ? { $_ -ne $time }) -join ' ') })
    }
    $res = [ordered]@{ ok = $true; chat = $title; count = $msgs.Count; messages = @($msgs | select -Last $n) }
    # 还原：老板原来开着的会话 / 组织
    if (-not $already -and $prevChat) { $pc = Cards | ? { ((CardInfo $_).name -replace '\s', '') -eq $prevChat } | select -First 1; if ($pc) { Invoke1 $pc; $res.restored = $prevChat } }
    if ($switched) { $r2 = RestoreTenant $prevT $tenant; $res.restored_tenant = $(if ($r2) { $r2 } else { '没能切回原来的组织（会话列表对不上），请看一眼飞书' }) }
    Out $res
  }
  'send' {   # 只在 pcctl lock 里调用（mini 上 fs send 负责）：打开会话 → 核对标题一字不差 → 输入框必须是空的 → 给焦点写字 →
             # 核对一字不差 → 回车前再核（老板没动键鼠 / 飞书在前台 / 标题 / 焦点在输入框 / 字没变）→ 回车 → 核对页面出现原句 → 切回原会话、原组织
    if (-not ('FsK' -as [type])) { Add-Type @"
using System; using System.Runtime.InteropServices;
public class FsK { [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="PostMessageW")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l); }
"@ }
    $name = (B64 $A1).Trim(); $txt = (B64 $A2); $mode = $A3; $dry = ($mode -eq 'dry'); $tenant = (B64 $A4).Trim()
    if (@('dry', 'send', 'test-preenter') -notcontains $mode) { Fail ('不认识的发送模式：' + $mode) }
    if ($mode -eq 'test-preenter' -and $name -notmatch '测试') { Fail '测试钩子只能对名字带「测试」的会话用' }
    if (-not $name -or -not $txt.Trim()) { Fail '要给会话名和文字' }
    if ($txt -match '[\r\n]') { Fail '只支持一行（换行会被当成回车提前发出）' }
    $want = ($name -replace '\s', '')
    GuardView; $script:NoGuard = $true            # 开始前判一次老板在不在用飞书；之后的前台是我们自己调的
    $sw = [Diagnostics.Stopwatch]::StartNew()
    function BossQuiet { ([FsW]::Idle() + 0.7) -ge $sw.Elapsed.TotalSeconds }   # PostMessage/SetFocus 不算键鼠输入；空闲时间比我们开始后的时长短 = 老板动过
    function FsFg { try { $pids -contains ($AE::FromHandle([FsW]::GetForegroundWindow())).Current.ProcessId } catch { $false } }
    function EdText2 { try { $ed.GetCurrentPattern([Windows.Automation.TextPattern]::Pattern).DocumentRange.GetText(-1) } catch { '?' } }
    function Norm($t) { $x = ($t -replace [char]0x200B, '') -replace '\s', ''; $x.Replace('按住右Alt说话', '').Replace('发送给' + $want, '') }
    function EdFocused { try { $f = $AE::FocusedElement; if (-not $f) { return $false }
        $tw = [Windows.Automation.TreeWalker]::RawViewWalker; $x = $f
        for ($k = 0; $k -lt 8 -and $x; $k++) { if ([Windows.Automation.Automation]::Compare($x, $ed)) { return $true }; $x = $tw.GetParent($x) }
        ($pids -contains $f.Current.ProcessId) -and ($f.Current.ClassName -match 'editor-kit-container|ProseMirror') -and ($f.Current.BoundingRectangle -eq $ed.Current.BoundingRectangle) } catch { $false } }
    function PostKey($vk, $ms) { [void][FsK]::PostMessage($hw, 0x0100, [IntPtr]$vk, [IntPtr]1); [void][FsK]::PostMessage($hw, 0x0101, [IntPtr]$vk, [IntPtr]0xC0000001); Start-Sleep -Milliseconds $ms }
    function SafeClear { if (-not $ed) { return '' }
      if (-not (BossQuiet)) { return '老板中途动了键鼠，没敢按退格，输入框里可能留着刚写的字，请看一眼' }
      if (-not (FsFg) -or -not (EdFocused)) { return '焦点不在这个输入框上，没敢按退格，输入框里可能留着刚写的字，请看一眼' }
      $n = (EdText2).Length + 3; for ($i = 0; $i -lt $n; $i++) { PostKey 8 25 }; Start-Sleep -Milliseconds 600
      $left = EdText2; if (Norm $left) { return ('按了退格还剩：' + $left) }; '' }
    $prevChat = CurChat; $already = ($prevChat -eq $want); $prevT = ''; $switched = $false
    $res = [ordered]@{ ok = $false; sent = $false; verified = $false; dry = $dry; chat = ''; prev = $prevChat }
    $ed = $null; $typed = $false
    try {
      $card = $null
      if (-not $already) {
        $card = Cards | ? { (CardInfo $_).name -eq $name } | select -First 1
        if (-not $card -and $tenant) { $prevT = SwitchTenant $tenant; $switched = [bool]$prevT; if ($switched) { $prevChat = '' }; $card = Cards | ? { (CardInfo $_).name -eq $name } | select -First 1 }
        if (-not $card) { throw ('会话列表里没有名字一字不差的「' + $name + '」（不在当前组织就加 --tenant 组织名）') }
        Invoke1 $card; Start-Sleep 1.5
      }
      $title = ''; for ($i = 0; $i -lt 10 -and $title -ne $want; $i++) { $title = CurChat; if ($title -ne $want) { Start-Sleep -Milliseconds 400; [void][FsW]::Wake($hw) } }
      $res.chat = $title; if ($title -ne $want) { throw ('打开的会话标题是「' + $title + '」，和「' + $name + '」对不上，没写字') }
      $chat = DocNamed 'messenger-chat'; if (-not $chat) { throw '读不到会话区（只支持在主窗口消息页打开的会话），没写字' }
      for ($i = 0; $i -lt 10 -and -not $ed; $i++) { $ed = @($chat.FindAll('Descendants', (Cond $AE::ControlTypeProperty ([Windows.Automation.ControlType]::Group))) | ? { $_.Current.ClassName -match 'editor-kit-container|ProseMirror' }) | select -First 1; if (-not $ed) { Start-Sleep -Milliseconds 300; [void][FsW]::Wake($hw) } }
      if (-not $ed) { throw '找不到输入框，没写字' }
      $before = EdText2; $res.before = $before
      if (Norm $before) { $ed = $null; throw ('输入框里本来就有字（可能是老板的草稿）：「' + $before + '」，不动它，没发') }
      if (-not (BossQuiet)) { throw '老板刚动了键鼠，没写字' }
      $ed.SetFocus(); Start-Sleep -Milliseconds 400
      if (-not (FsFg) -or -not (EdFocused)) { throw '给焦点后飞书不在前台、或焦点不在这个输入框，没写字' }
      $typed = $true
      foreach ($ch in $txt.ToCharArray()) { [void][FsK]::PostMessage($hw, 0x0102, [IntPtr][int]$ch, [IntPtr]1) }
      $got = ''; for ($i = 0; $i -lt 8; $i++) { Start-Sleep -Milliseconds 400; $got = EdText2; if ((Norm $got) -eq (Norm $txt)) { break } }
      $res.typed = $got
      if ((Norm $got) -ne (Norm $txt)) { throw '写进去的和要发的不一致，没发' }
      if ($dry) { $typed = $false; $left = SafeClear; $res.after = (EdText2); if ($left) { throw ('试填已核对一致，但清空时：' + $left) }; $res.ok = $true; $res.msg = '试填：写入核对一致，已删掉，没发' }
      else {
        # 回车前再核一次
        if (-not (BossQuiet)) { throw '回车前核对：老板动了键鼠，没发' }
        if (-not (FsFg)) { throw '回车前核对：飞书不在前台了，没发' }
        $t2 = CurChat; if ($t2 -ne $want) { throw ('回车前核对：当前会话变成「' + $t2 + '」，没发') }
        if (-not (EdFocused)) { throw '回车前核对：焦点不在这个输入框，没发' }
        if ((Norm (EdText2)) -ne (Norm $txt)) { throw '回车前核对：输入框里的字变了，没发' }
        if ($mode -eq 'test-preenter') { throw '（测试钩子）回车前核对：模拟当前会话对不上，没发' }
        PostKey 0x0D 300; $res.sent = $true; $typed = $false
        $w2 = ($txt -replace '\s', '')
        for ($i = 0; $i -lt 6 -and -not $res.verified; $i++) { Start-Sleep -Milliseconds 700; [void][FsW]::Wake($hw)
          $items = @($chat.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) | ? { $_.Current.ClassName -like 'NewMessageContextMenuTrigger*' } | select -Last 5)
          $res.verified = [bool]($items | ? { (((Texts $_) -join '') -replace '\s', '').Contains($w2) }) -and -not (Norm (EdText2)) }
        $res.after = (EdText2); $res.ok = $true
        if (-not $res.verified) { $res.msg = '已按回车，但没在页面上核对到原句：先 fs read 看一眼有没有发出去，不要直接重发' }
      }
    } catch { $res.err = $_.ToString(); if ($typed) { $res.cleanup = (SafeClear); if (-not $res.cleanup) { $res.cleanup = '已删干净' } } }
    finally {
      if (-not $already -and $prevChat) { $pc = Cards | ? { ((CardInfo $_).name -replace '\s', '') -eq $prevChat } | select -First 1; if ($pc) { Invoke1 $pc; $res.restored = $prevChat } }
      if ($switched) { $r2 = RestoreTenant $prevT $tenant; $res.restored_tenant = $(if ($r2) { $r2 } else { '没能切回原来的组织（会话列表对不上），请看一眼飞书' }) }
    }
    Out $res
  }
  default { Fail ('不认识的命令：' + $Cmd) }
}
