# fsagent.ps1 — 读飞书桌面版（老板笔记本，已登录）的会话列表和群消息：只用 UI Automation 读无障碍树，不动鼠标键盘、不抢前台、
# 不碰剪贴板，不读飞书本地数据/token/cookie，不调飞书接口。由 mini 上的 ~/tools/feishu/fs 调用。
# 用法: fsagent.ps1 chats [N] | tenants | read <名字b64> [N] [<组织b64>]
param([string]$Cmd = 'chats', [string]$A1 = '', [string]$A2 = '', [string]$A3 = '')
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
function GuardView {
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
  default { Fail ('不认识的命令：' + $Cmd) }
}
