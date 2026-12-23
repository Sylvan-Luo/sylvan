"""voicemate 读网页（只读）。公开网页由大脑模型自己的 WebFetch 读；这里管两种：
  - PDF 链接：下载到 mini 临时目录，提取文字，读完删；
  - 要登录的网站 / 老板浏览器里开着的页面：用 pcweb 在专用 Chrome 里开一个本助理自己的标签（PCWEB_SESSION=voicemate），
    读正文后 pcweb done 关掉。不点、不填、不提交任何东西。
"""
import os, re, shutil, subprocess, tempfile, time, urllib.request

PCWEB = shutil.which("pcweb") or os.path.expanduser("~/.local/bin/pcweb")
ENV = dict(os.environ, PCWEB_SESSION="voicemate")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"


def safe_url(url):
    """记录和给模型看的网址：只留域名和路径（查询参数里可能有登录凭证）。"""
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return "%s://%s%s" % (u.scheme or "https", u.netloc, u.path)


def _pc(*args, timeout=60):
    r = subprocess.run([PCWEB, *args], capture_output=True, text=True, timeout=timeout, env=ENV)
    return (r.stdout or "").strip(), (r.stderr or "").strip()


def is_pdf(url):
    if re.search(r"\.pdf($|[?#])", url, re.I):
        return True
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=8) as r:
            return "pdf" in (r.headers.get("Content-Type") or "").lower()
    except Exception:
        return False


def read_pdf(url, limit=14000):
    import files
    tmp = tempfile.mkdtemp(prefix="vm-web-")
    try:
        p = os.path.join(tmp, "doc.pdf")
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r, open(p, "wb") as f:
            f.write(r.read(80 * 1024 * 1024))
        x = subprocess.run([files.PDFPY, "-I", "-c", files.EXTRACT, p], capture_output=True, text=True, timeout=120)
        t = x.stdout or ("提取失败：" + x.stderr[-200:])
        return "【PDF %s】\n%s" % (safe_url(url), t[:limit] + ("\n……（后面还有 %d 字）" % (len(t) - limit) if len(t) > limit else ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def read_browser(url, limit=14000):
    """专用 Chrome 里开自己的标签读正文，读完关掉。"""
    try:
        out, err = _pc("new", url)
        if "Error" in err or "失败" in out:
            return "专用浏览器打不开：%s" % (err or out)[-200:]
        for _ in range(20):                      # 等页面加载完（最多约 10 秒）
            st, _ = _pc("eval", "document.readyState")
            if "complete" in st:
                break
            time.sleep(0.5)
        time.sleep(1.0)                          # 给前端渲染一点时间
        title, _ = _pc("eval", "document.title")
        text, err = _pc("text")
        if not text:
            return "页面没读到文字（%s）" % err[-200:]
        login = re.search(r"登录|统一身份认证|IAAA|Sign in|扫码", text[:600]) and len(text) < 1500
        head = "【%s】%s\n" % (title.strip('"'), safe_url(url))
        if login:
            head += "（看起来是登录页：专用浏览器里这个网站没登录。告诉老板需要他在专用浏览器里登录一次，你不能替他登录。）\n"
        return head + text[:limit] + ("\n……（后面还有 %d 字）" % (len(text) - limit) if len(text) > limit else "")
    finally:
        try: _pc("done", timeout=30)
        except Exception: pass


def read(url, limit=14000):
    url = (url or "").strip().strip('"')
    if not re.match(r"https?://", url):
        url = "https://" + url
    try:
        if is_pdf(url):
            try:
                return read_pdf(url, limit)
            except Exception as e:                 # 要登录的 PDF：mini 下载不了，退回专用浏览器
                pass
        return read_browser(url, limit)
    except Exception as e:
        return "读网页失败：%s" % e
