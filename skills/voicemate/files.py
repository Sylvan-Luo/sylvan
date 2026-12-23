"""voicemate 笔记本文件能力：经 tsx sh mac（PowerShell）/ tsx pull / desk 操作老板的 Windows 笔记本。

查看（不确认）：ls 列目录、find 找文件、read 读内容（拉到 mini 临时目录提取文字，读完删）、open 用默认程序打开。
操作（确认卡）：mkdir / copy / move / rename / zip / unzip / recycle / put / tidy。
  红卡（只认点击）：recycle（只进回收站，不彻底删）、会覆盖已有文件、超过 20 个文件、系统或程序目录、tidy（批量）。
路径写法：~/Desktop/…、~/Downloads/…、~/Documents/…、桌面/…、或 D:\\… 完整路径；PowerShell 端统一换成真实路径
（老板桌面在 OneDrive / 华为迁移目录里也对）。
"""
import json, os, re, shutil, subprocess, tempfile

TSX = shutil.which("tsx") or os.path.expanduser("~/.local/bin/tsx")
DESK = shutil.which("desk") or os.path.expanduser("~/.local/bin/desk")
PDFPY = os.path.expanduser("~/.venvs/pdf/bin/python")

PS_HEAD = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function Resolve-VmPath([string]$p) {
  $p = $p.Trim().Trim('"') -replace '/', '\'
  $desk = [Environment]::GetFolderPath('Desktop'); $docs = [Environment]::GetFolderPath('MyDocuments')
  try { $dl = (New-Object -ComObject Shell.Application).NameSpace('shell:Downloads').Self.Path } catch { $dl = Join-Path $HOME 'Downloads' }
  $map = @(@('~\Desktop', $desk), @('~\桌面', $desk), @('桌面', $desk), @('Desktop', $desk), @('~\Downloads', $dl), @('~\下载', $dl),
           @('下载', $dl), @('~\Documents', $docs), @('~\文档', $docs), @('文档', $docs), @('~', $HOME))
  foreach ($m in $map) {
    if ($p -eq $m[0]) { return $m[1] }
    if ($p.StartsWith($m[0] + '\')) { return Join-Path $m[1] $p.Substring($m[0].Length + 1) }
  }
  if ($p -match '^[A-Za-z]:\\' -or $p.StartsWith('\\')) { return $p }
  return Join-Path $desk $p
}
function J($o) { $o | ConvertTo-Json -Compress -Depth 4 }
'''


def q(s):
    """PowerShell 单引号字符串。"""
    return "'" + str(s).replace("'", "''") + "'"


def ps(script, timeout=60):
    r = subprocess.run([TSX, "sh", "mac", "--timeout", str(timeout)], input=PS_HEAD + script, capture_output=True,
                       text=True, timeout=timeout + 30)
    out = (r.stdout or "").strip()
    if r.returncode != 0 and not out:
        raise RuntimeError((r.stderr or "笔记本没回应").strip()[-300:])
    return out


def psj(script, timeout=60):
    out = ps(script, timeout)
    line = [l for l in out.splitlines() if l.strip().startswith(("{", "["))]
    if not line:
        raise RuntimeError(out[-300:] or "没有输出")
    return json.loads(line[-1])


def human(n):
    n = n or 0
    return "%.1fMB" % (n / 1e6) if n >= 1e6 else "%dKB" % max(1, n // 1000) if n else "0"


# ---------------- 查看 ----------------
def ls(path="~/Desktop", n=60):
    d = psj(r'''
$p = Resolve-VmPath %s
$it = Get-ChildItem -LiteralPath $p -Force -ErrorAction Stop | Where-Object { -not $_.Name.StartsWith('.') -and $_.Name -ne 'desktop.ini' } |
      Sort-Object -Property @{e={-not $_.PSIsContainer}}, @{e={$_.LastWriteTime}; Descending=$true} | Select-Object -First %d
$o = @($it | ForEach-Object {
  $t = ''; if ($_.Extension -eq '.lnk') { try { $t = (New-Object -ComObject WScript.Shell).CreateShortcut($_.FullName).TargetPath } catch {} }
  @{n=$_.Name; d=[bool]$_.PSIsContainer; s=$(if($_.PSIsContainer){0}else{$_.Length}); m=$_.LastWriteTime.ToString('MM-dd HH:mm'); t=$t} })
J @{path=$p; total=(Get-ChildItem -LiteralPath $p -Force).Count; items=$o}
''' % (q(path), n))
    lines = ["【%s】共 %d 项（文件夹在前，按修改时间新→旧）" % (d["path"], d["total"])]
    for i in d.get("items") or []:
        lines.append("- %s%s　%s%s" % (i["n"], "/" if i["d"] else "", i["m"], "" if i["d"] else "　" + human(i["s"])) +
                     ("　→ " + i["t"] if i.get("t") else ""))
    return "\n".join(lines)


def find(name="", ext="", days=0, root="", n=30):
    roots = [root] if root else ["~/Desktop", "~/Downloads", "~/Documents", "D:\\桌面大文件"]
    d = psj(r'''
$roots = @(%s) | ForEach-Object { Resolve-VmPath $_ } | Where-Object { Test-Path -LiteralPath $_ }
$name = %s; $ext = %s; $days = %d
$r = foreach ($rt in $roots) { Get-ChildItem -LiteralPath $rt -Recurse -Force -ErrorAction SilentlyContinue -Depth 6 |
  Where-Object { ($name -eq '' -or $_.Name -like "*$name*") -and ($ext -eq '' -or $_.Extension -eq ".$ext") -and
                 ($days -le 0 -or $_.LastWriteTime -gt (Get-Date).AddDays(-$days)) -and $_.FullName -notmatch '\\(node_modules|\.git|__pycache__)\\' } }
$r = @($r | Sort-Object LastWriteTime -Descending | Select-Object -First %d)
J @{items=@($r | ForEach-Object { @{p=$_.FullName; d=[bool]$_.PSIsContainer; s=$(if($_.PSIsContainer){0}else{$_.Length}); m=$_.LastWriteTime.ToString('yyyy-MM-dd HH:mm')} })}
''' % (",".join(q(x) for x in roots), q(name), q(ext.lstrip(".")), int(days or 0), n), timeout=90)
    its = d.get("items") or []
    if not its:
        return "没找到（名字含“%s” 类型 %s 最近 %s 天，范围 %s）。" % (name, ext or "不限", days or "不限", "、".join(roots))
    return "【找到 %d 个（新→旧）】\n" % len(its) + "\n".join(
        "- %s%s　%s%s" % (i["p"], "\\" if i["d"] else "", i["m"], "" if i["d"] else "　" + human(i["s"])) for i in its)


EXTRACT = r'''
import sys, os
p = sys.argv[1]; ext = os.path.splitext(p)[1].lower(); out = []
if ext == ".pdf":
    import fitz; doc = fitz.open(p); out.append("[PDF 共 %d 页]" % len(doc))
    for i, pg in enumerate(doc):
        out.append("\n--- 第 %d 页 ---\n" % (i + 1) + pg.get_text())
elif ext == ".docx":
    import docx; d = docx.Document(p)
    out += [x.text for x in d.paragraphs]
    for t in d.tables:
        for r in t.rows: out.append(" | ".join(c.text for c in r.cells))
elif ext in (".xlsx", ".xlsm", ".xls", ".csv"):
    import pandas as pd
    sheets = {"csv": pd.read_csv(p)} if ext == ".csv" else pd.read_excel(p, sheet_name=None)
    for name, df in sheets.items():
        out.append("[表 %s：%d 行 %d 列]" % (name, len(df), len(df.columns)))
        num = df.select_dtypes("number")
        if len(num.columns):
            out.append("各数值列合计：" + "；".join("第%d列「%s」合计 %s，平均 %s" % (list(df.columns).index(c) + 1, c, round(num[c].sum(), 4), round(num[c].mean(), 4)) for c in num.columns))
        out.append(df.head(200).to_csv(index=False))
elif ext == ".pptx":
    from zipfile import ZipFile; import re
    z = ZipFile(p)
    for n in sorted((x for x in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml", x)), key=lambda s: int(re.findall(r"\d+", s)[0])):
        out.append("--- %s ---\n" % n.split("/")[-1] + " ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(n).decode("utf8"))))
else:
    raw = open(p, "rb").read()
    for enc in ("utf-8", "gbk", "utf-16"):
        try: out.append(raw.decode(enc)); break
        except Exception: pass
text = "\n".join(out)
import re as _re
han = len(_re.findall(r"[\u4e00-\u9fff]", text)); words = len(_re.findall(r"[A-Za-z]+", text))
print("[统计] 汉字 %d 个，英文单词 %d 个，总字符 %d" % (han, words, len(text)))
print(text)
'''


def read(path, limit=12000):
    """拉到 mini 临时目录，提取文字（读完即删，不留副本）。"""
    info = psj(r'''$p = Resolve-VmPath %s; $i = Get-Item -LiteralPath $p; J @{p=$i.FullName; s=$i.Length; d=[bool]$i.PSIsContainer}''' % q(path))
    nogo(info["p"])
    if info["d"]:
        return ls(info["p"])
    if info["s"] > 200e6:
        return "文件太大（%s），不读。" % human(info["s"])
    tmp = tempfile.mkdtemp(prefix="vm-read-")
    try:
        r = subprocess.run([TSX, "pull", "mac", info["p"], "-d", tmp], capture_output=True, text=True, timeout=300)
        files = [os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs]
        if not files:
            return "拉取失败：" + (r.stderr or r.stdout)[-200:]
        x = subprocess.run([PDFPY, "-I", "-c", EXTRACT, files[0]], capture_output=True, text=True, timeout=120)
        text = x.stdout or ("提取失败：" + x.stderr[-300:])
        head = "【%s（%s）】\n" % (info["p"], human(info["s"]))
        if len(text) > limit:
            text = text[:limit] + "\n……（后面还有 %d 字没给你，需要就让老板说读哪一部分）" % (len(text) - limit)
        return head + text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def open_file(path):
    d = psj(r'''$p = Resolve-VmPath %s; if (-not (Test-Path -LiteralPath $p)) { J @{ok=$false; p=$p}; exit }
J @{ok=$true; p=$p}''' % q(path))
    if not d["ok"]:
        return "没有这个文件：" + d["p"]
    nogo(d["p"])
    if os.path.splitext(d["p"])[1].lower() in (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".lnk", ".js", ".reg"):
        return "这是程序或脚本（%s），我不直接运行，要的话你自己双击。" % d["p"]
    psj("Start-Process -FilePath %s; J @{ok=$true}" % q(d["p"]))
    return "已在笔记本上打开 " + d["p"]


# ---------------- 操作 ----------------
OPS = {"mkdir": "新建文件夹", "copy": "复制", "move": "移动", "rename": "重命名", "zip": "打包压缩", "unzip": "解压",
       "recycle": "移到回收站", "put": "从 mini 送到桌面", "tidy": "整理桌面"}
# 组长 12-23：系统目录、会话台/看门狗/微信工具/ClaudeHub 的目录一律不碰（不读、不打开、不操作）
NOGO_RE = re.compile(r"^[A-Za-z]:\\(Windows|Program Files|Program Files \(x86\)|ProgramData)(\\|$)|\\AppData(\\|$)|^[A-Za-z]:\\ClaudeHub(\\|$)|"
                     r"ClaudeHub|ClaudeChrome|callcue|WeChat Files|xwechat_files|\\Tencent\\|^[A-Za-z]:\\?$", re.I)


def nogo(*paths):
    for x in paths:
        if x and NOGO_RE.search(x):
            raise RuntimeError("这个位置不碰（系统目录或会话台、看门狗、微信工具的目录）：%s" % x)


SYS_RE = re.compile(r"^[A-Za-z]:\\(Windows|Program Files|Program Files \(x86\)|ProgramData)(\\|$)|\\AppData\\|^C:\\?$|^[A-Za-z]:\\?$", re.I)


def preflight(a):
    """执行前核对：解析真实路径、数文件、看会不会覆盖。返回卡片信息 {src,dst,count,exists,red,why,desc}。"""
    op = a.get("op")
    if op not in OPS:
        raise RuntimeError("不认识的文件操作 %s" % op)
    if op == "tidy":
        return {"desc": "按桌面整理规则把散落的文件放进类别文件夹（desk tidy，可用 desk undo 撤销）", "red": True, "why": "批量整理"}
    if op == "put":
        src = os.path.expanduser(a.get("src", ""))
        if not os.path.exists(src):
            raise RuntimeError("mini 上没有这个文件：%s" % src)
        return {"src": src, "dst": a.get("dst") or "", "desc": "把 mini 上的 %s 送到桌面「%s」" % (src, a.get("dst") or "自动分类"),
                "red": False, "why": "", "count": 1}
    d = psj(r'''
$src = %s; $dst = %s; $op = %s
$s = if ($src) { Resolve-VmPath $src } else { '' }
$t = if ($dst) { if ($op -eq 'rename') { Join-Path (Split-Path $s) $dst } else { Resolve-VmPath $dst } } else { '' }
$cnt = 0; $sexist = $false
if ($s) { $items = @(Get-Item -Path $s -Force -ErrorAction SilentlyContinue); $sexist = $items.Count -gt 0
  foreach ($i in $items) { if ($i.PSIsContainer) { $cnt += 1 + @(Get-ChildItem -LiteralPath $i.FullName -Recurse -Force -ErrorAction SilentlyContinue).Count } else { $cnt += 1 } } }
$final = $t
if ($t -and ($op -in 'copy','move') -and (Test-Path -LiteralPath $t -PathType Container) -and $s -and $s -notmatch '[\*\?]') { $final = Join-Path $t (Split-Path $s -Leaf) }
if ($op -eq 'zip' -and $t -and -not $t.ToLower().EndsWith('.zip')) { $final = $t + '.zip' }
J @{s=$s; t=$final; count=$cnt; sexist=$sexist; exists=$(if($final -and $op -ne 'unzip' -and -not (($op -in 'copy','move') -and ($final -eq $t) -and (Test-Path -LiteralPath $t -PathType Container))){Test-Path -LiteralPath $final}else{$false}); tdir=$(if($t){Test-Path -LiteralPath $t -PathType Container}else{$false})}
''' % (q(a.get("src", "")), q(a.get("dst", "")), q(op)))
    if op != "mkdir" and not d["sexist"]:
        raise RuntimeError("找不到源文件：%s" % (d["s"] or a.get("src")))
    if op == "mkdir":
        d["s"], d["t"], d["count"] = "", d["t"] or d["s"], 0
    nogo(d["s"], d["t"])
    red, why = False, []
    if op in ("move", "rename"):
        red = True; why.append("移动/改名已有文件")
    if op == "unzip" and d.get("tdir"):
        red = True; why.append("解压到已有文件夹，可能覆盖同名文件")
    if op == "recycle":
        red = True; why.append("删除（只进回收站）")
    if d["exists"] and op in ("copy", "move", "rename", "zip", "mkdir"):
        if op == "mkdir":
            raise RuntimeError("文件夹已经有了：%s" % d["t"])
        red = True; why.append("会覆盖已有文件")
    if d["count"] > 20:
        red = True; why.append("批量 %d 个文件" % d["count"])
    if any(SYS_RE.search(x or "") for x in (d["s"], d["t"])):
        red = True; why.append("系统或程序目录")
    verb = OPS[op]
    desc = {"mkdir": "新建文件夹 %s" % d["t"], "recycle": "把 %s 移到回收站（%d 个文件）" % (d["s"], d["count"]),
            "rename": "把 %s 改名为 %s" % (d["s"], os.path.basename(d["t"].replace("\\", "/"))),
            "unzip": "把 %s 解压到 %s" % (d["s"], d["t"])}.get(op, "%s %s → %s（%d 个文件）" % (verb, d["s"], d["t"], d["count"]))
    return {"src": d["s"], "dst": d["t"], "count": d["count"], "exists": d["exists"], "red": red, "why": "、".join(why), "desc": desc}


def execute(op, pf):
    s, t = pf.get("src", ""), pf.get("dst", "")
    if op == "tidy":
        r = subprocess.run([DESK, "tidy"], capture_output=True, text=True, timeout=600)
        return (r.stdout or r.stderr).strip()[-400:]
    if op == "put":
        cmd = [DESK, "put", s] + (["-c", t] if t else [])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout)[-300:])
        return (r.stdout or "").strip()[-300:]
    body = {
        "mkdir": "New-Item -ItemType Directory -Path $t | Out-Null",
        "copy": "Copy-Item -Path $s -Destination $t -Recurse -Force",
        "move": "Move-Item -Path $s -Destination $t -Force",
        "rename": "Rename-Item -LiteralPath $s -NewName (Split-Path $t -Leaf) -Force",
        "zip": "Compress-Archive -Path $s -DestinationPath $t -Force",
        "unzip": "Expand-Archive -LiteralPath $s -DestinationPath $t -Force",
        "recycle": ("Add-Type -AssemblyName Microsoft.VisualBasic; foreach ($i in @(Get-Item -Path $s -Force)) { "
                    "if ($i.PSIsContainer) { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($i.FullName, 'OnlyErrorDialogs', 'SendToRecycleBin') } "
                    "else { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($i.FullName, 'OnlyErrorDialogs', 'SendToRecycleBin') } }"),
    }[op]
    d = psj("$s = %s; $t = %s\ntry { %s; J @{ok=$true} } catch { J @{ok=$false; e=$_.Exception.Message} }" % (q(s), q(t), body), timeout=600)
    if not d.get("ok"):
        raise RuntimeError(d.get("e", "失败"))
    return "完成"
