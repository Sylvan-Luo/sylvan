# -*- coding: utf-8 -*-
"""wxread — 直接从微信 4.x 本地数据库读消息（在用户 Windows 电脑上运行）

子命令（结果都是一行 JSON，供 mini 上的 wxr 解析）：
  wxread who                     当前登录账号、数据目录、各库密钥是否就绪
  wxread keys [--rescan]         扫描/校验数据库密钥（存 keys.json，不外传）
  wxread unread [--all]          未读会话列表（默认只私聊；--all 含群聊/公众号）
  wxread recent [N] [--all]      最近 N 个会话（默认 private，30）
  wxread read <b64name> [N] [--all]   读某个会话最近 N 条消息（name 可为备注/昵称/微信号/wxid）
  wxread search <b64kw> [N]      在消息里搜关键词（最近的 N 条命中）

只读本机、本人账号的数据库。解密出来的临时文件用完即删，密钥只留在本机 keys.json。
"""
import sys, os, re, json, time, glob, shutil, hashlib, sqlite3, tempfile, base64, struct, ctypes
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wxcrypt

LOCAL = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
STORE = os.path.join(LOCAL, 'ClaudeWx')
KEYFILE = os.path.join(STORE, 'wx_keys.json')
os.makedirs(STORE, exist_ok=True)

# ---------------- 找到当前账号的数据目录 ----------------

def data_roots():
    """返回所有候选的 xwechat_files 目录。"""
    cands = []
    ini = glob.glob(os.path.join(os.environ.get('APPDATA', ''), 'Tencent', 'xwechat', 'config', '*.ini'))
    for f in ini:
        try:
            v = open(f, encoding='utf-8', errors='ignore').read().strip().strip('\x00').strip()
            if v:
                cands.append(os.path.join(v, 'xwechat_files'))
        except Exception:
            pass
    docs = os.path.join(os.environ.get('USERPROFILE', os.path.expanduser('~')), 'Documents', 'xwechat_files')
    cands.append(docs)
    # 华为网盘等把 Documents 映射走了
    for drv in ('C:', 'D:', 'E:', 'F:'):
        cands.append(drv + r'\Tencent\WeChat\xwechat_files')
    seen = []
    for c in cands:
        c = os.path.normpath(c)
        if c not in seen and os.path.isdir(c):
            seen.append(c)
    return seen


def account_dirs():
    """所有 wxid_* 账号目录，含其 db_storage，按消息库最近修改时间排序（最新=当前账号）。"""
    out = []
    for root in data_roots():
        for d in glob.glob(os.path.join(root, 'wxid_*')):
            dbroot = os.path.join(d, 'db_storage')
            msg = os.path.join(dbroot, 'message', 'message_0.db')
            if os.path.isfile(msg):
                mt = 0
                for p in glob.glob(os.path.join(dbroot, 'message', 'message_*.db*')):
                    try:
                        mt = max(mt, os.path.getmtime(p))
                    except OSError:
                        pass
                out.append((mt, d, dbroot))
    out.sort(reverse=True)
    return out


def active_account():
    accs = account_dirs()
    if not accs:
        raise SystemExit(json.dumps({'ok': False, 'msg': '没找到微信数据目录（xwechat_files）'}, ensure_ascii=False))
    mt, d, dbroot = accs[0]
    return d, dbroot


# ---------------- 从进程内存取数据库密钥（Config.Cipher） ----------------

_k32 = ctypes.WinDLL('kernel32', use_last_error=True)
class _MBI(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', wintypes.DWORD), ('PartitionId', wintypes.WORD),
                ('RegionSize', ctypes.c_size_t), ('State', wintypes.DWORD),
                ('Protect', wintypes.DWORD), ('Type', wintypes.DWORD)]
for _fn, _res, _arg in [('OpenProcess', wintypes.HANDLE, None),
                        ('VirtualQueryEx', ctypes.c_size_t, [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t]),
                        ('ReadProcessMemory', wintypes.BOOL, [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]),
                        ('CloseHandle', wintypes.BOOL, [wintypes.HANDLE])]:
    _f = getattr(_k32, _fn); _f.restype = _res
    if _arg:
        _f.argtypes = _arg

_NAME = b'com.Tencent.WCDB.Config.Cipher'
# 内置异或掩码（微信 4.1+，社区 fangbm/wxdb、TANGandXUE/wcdb-key-tool）
_MASK = bytes.fromhex('d2c7442458020000004889442450488b450048844c2448488944254048584c24')
_READABLE = {0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80}


def _main_pid():
    """内存占用最大的 Weixin.exe（主进程）。"""
    import subprocess
    ps = ("Get-Process Weixin -ErrorAction SilentlyContinue | Sort-Object WorkingSet64 -Descending | "
          "Select-Object -First 1 -ExpandProperty Id")
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, timeout=30)
        return int(out.stdout.strip())
    except Exception:
        return 0


def _scan_keys(dbroot):
    """扫主进程内存，返回 {相对路径: enc_key_hex}，只收通过 HMAC 校验的。"""
    pid = _main_pid()
    if not pid:
        return {}, '微信没在运行（找不到 Weixin.exe）'
    h = _k32.OpenProcess(0x0410, False, pid)
    if not h:
        return {}, '打不开微信进程内存（错误 %d）' % ctypes.get_last_error()
    try:
        def regions():
            addr = 0; mbi = _MBI()
            while _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
                base = mbi.BaseAddress or 0; size = mbi.RegionSize
                if mbi.State == 0x1000 and (mbi.Protect & 0xFF) in _READABLE and size < 512 << 20:
                    yield base, size
                addr = base + size
                if addr >= 0x7fffffffffff:
                    break

        def rd(a, n):
            buf = ctypes.create_string_buffer(n); m = ctypes.c_size_t()
            return buf.raw[:m.value] if _k32.ReadProcessMemory(h, ctypes.c_void_p(a), buf, n, ctypes.byref(m)) else b''

        regs = list(regions())
        name_addrs = set()
        for base, size in regs:
            raw = rd(base, size)
            i = raw.find(_NAME)
            while i >= 0:
                name_addrs.add(base + i); i = raw.find(_NAME, i + 1)
        if not name_addrs:
            return {}, '内存里没找到 Config.Cipher（微信版本可能不兼容）'
        patterns = {struct.pack('<QQ', n, len(_NAME)): n for n in name_addrs}
        hits = []
        for base, size in regs:
            raw = rd(base, size)
            for pat in patterns:
                i = raw.find(pat)
                while i >= 0:
                    hits.append(base + i); i = raw.find(pat, i + 1)
        salt2enc = {}
        for H in hits:
            node = rd(H - 0x10, 0x50)
            if len(node) < 0x50:
                continue
            namep, = struct.unpack_from('<Q', node, 0x10)
            ln, = struct.unpack_from('<Q', node, 0x18)
            if namep not in name_addrs or ln != len(_NAME):
                continue
            cfg, = struct.unpack_from('<Q', node, 0x28)
            if not (0x10000 <= cfg < 0x800000000000):
                continue
            obj = rd(cfg + 0x88, 0x28)
            if len(obj) < 0x18:
                continue
            dptr, = struct.unpack_from('<Q', obj, 0x08)
            dlen, = struct.unpack_from('<Q', obj, 0x10)
            if not (99 <= dlen <= 1024) or not (0x10000 <= dptr < 0x800000000000):
                continue
            blob = rd(dptr, dlen)
            for cand in (bytes(blob[i] ^ _MASK[i % 32] for i in range(len(blob))), blob):
                m = re.search(rb"x'([0-9a-fA-F]{64})([0-9a-fA-F]{32})'", cand)
                if m:
                    salt2enc[m.group(2).decode().lower()] = m.group(1).decode().lower()
                    break
        out = {}
        for f in glob.glob(os.path.join(dbroot, '**', '*.db'), recursive=True):
            try:
                pg = open(f, 'rb').read(4096)
            except OSError:
                continue
            if len(pg) < 4096 or pg[:16] == b'SQLite format 3\x00':
                continue
            enc = salt2enc.get(pg[:16].hex())
            if enc and wxcrypt.check_key(bytes.fromhex(enc), pg):
                out[os.path.relpath(f, dbroot)] = enc
        return out, ('拿到 %d 个库的密钥' % len(out)) if out else '扫到候选但没有通过校验的密钥'
    finally:
        _k32.CloseHandle(h)


def load_keys(dbroot, rescan=False):
    """返回 {相对路径: enc_key_hex}。优先用缓存，失效或缺失则重扫。"""
    acc = os.path.basename(os.path.dirname(dbroot))
    cache = {}
    if os.path.isfile(KEYFILE):
        try:
            cache = json.load(open(KEYFILE))
        except Exception:
            cache = {}
    keys = cache.get(acc, {}) if not rescan else {}

    def valid(rel):
        enc = keys.get(rel)
        if not enc:
            return False
        try:
            pg = open(os.path.join(dbroot, rel), 'rb').read(4096)
        except OSError:
            return True  # 文件暂不在，不因此判失效
        return len(pg) < 4096 or wxcrypt.check_key(bytes.fromhex(enc), pg)

    need = [r for r in ('message/message_0.db', 'contact/contact.db', 'session/session.db') if not valid(r.replace('/', os.sep))]
    if rescan or need or not keys:
        scanned, _msg = _scan_keys(dbroot)
        if scanned:
            keys = scanned
            cache[acc] = keys
            tmp = KEYFILE + '.tmp'
            json.dump(cache, open(tmp, 'w'))
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, KEYFILE)
    return keys


# ---------------- 打开（复制+解密）数据库 ----------------

class DB:
    def __init__(self, dbroot, keys):
        self.dbroot = dbroot
        self.keys = keys
        self.tmp = tempfile.mkdtemp(prefix='wxr_')
        self.conns = {}

    def open(self, rel):
        rel_os = rel.replace('/', os.sep)
        if rel in self.conns:
            return self.conns[rel]
        enc = self.keys.get(rel) or self.keys.get(rel_os)
        if not enc:
            return None
        src = os.path.join(self.dbroot, rel_os)
        if not os.path.isfile(src):
            return None
        # 先把主库和 -wal 原样复制出来，避免边读边写读到半截
        base = os.path.join(self.tmp, rel.replace('/', '_').replace(os.sep, '_'))
        try:
            shutil.copy2(src, base + '.src')
            if os.path.isfile(src + '-wal'):
                shutil.copy2(src + '-wal', base + '.src-wal')
        except OSError:
            base2 = base + '.src'
            shutil.copy2(src, base2)
        wxcrypt.decrypt_db(base + '.src', base + '.db', bytes.fromhex(enc))
        con = sqlite3.connect(base + '.db')
        con.text_factory = lambda b: b  # 先拿原始字节，自己解
        self.conns[rel] = con
        return con

    def open_all_message(self):
        """所有 message_*.db 的连接。"""
        res = []
        for f in sorted(glob.glob(os.path.join(self.dbroot, 'message', 'message_*.db'))):
            rel = 'message/' + os.path.basename(f)
            con = self.open(rel)
            if con:
                res.append(con)
        return res

    def close(self):
        for c in self.conns.values():
            try:
                c.close()
            except Exception:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)


def s(v):
    """bytes->str（text_factory 返回 bytes）。"""
    if v is None:
        return ''
    if isinstance(v, bytes):
        return v.decode('utf-8', 'replace')
    return str(v)


# ---------------- 正文解压 + 类型渲染 ----------------

_dctx = None


def _unz(content):
    global _dctx
    if content is None:
        return ''
    if isinstance(content, str):
        return content
    if isinstance(content, (bytes, bytearray)):
        if content[:4] == b'\x28\xb5\x2f\xfd':
            try:
                import zstandard
                if _dctx is None:
                    _dctx = zstandard.ZstdDecompressor()
                return _dctx.decompress(bytes(content), max_output_size=1 << 22).decode('utf-8', 'replace')
            except Exception:
                return ''
        return content.decode('utf-8', 'replace')
    return str(content)


def _xml(tag, text):
    m = re.search(r'<%s[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>' % (tag, tag), text, re.S)
    return m.group(1).strip() if m else ''


def render(local_type, content, is_group):
    """返回 (纯文本展示, 是否真实文本内容)。
    微信把类型打包成 (子类型<<32)|基础类型，低 32 位是基础类型，高位是 appmsg 子类型。"""
    t = local_type & 0xFFFFFFFF
    packed_sub = local_type >> 32
    body = _unz(content)
    # 群消息正文前面常带 "wxid:\n"，去掉
    if is_group and t == 1:
        body = re.sub(r'^[\w\-@.]+:\n', '', body, count=1)
    if t == 1:
        return body.strip(), True
    if t == 3:
        return '[图片]', False
    if t == 34:
        m = re.search(r'voicelength="(\d+)"', body)
        sec = int(int(m.group(1)) / 1000) if m else 0
        return '[语音%s]' % (' %d 秒' % sec if sec else ''), False
    if t == 43:
        return '[视频]', False
    if t == 47:
        return '[动画表情]', False
    if t == 42:
        nk = _xml('nickname', body) or re.search(r'nickname="([^"]*)"', body)
        nk = nk.group(1) if hasattr(nk, 'group') else nk
        return '[名片%s]' % ('：' + nk if nk else ''), False
    if t == 48:
        lb = re.search(r'label="([^"]*)"|poiname="([^"]*)"', body)
        name = (lb.group(1) or lb.group(2)) if lb else ''
        return '[位置%s]' % ('：' + name if name else ''), False
    if t == 50:
        return '[语音/视频通话]', False
    if t in (10000, 10002):
        txt = re.sub(r'<[^>]+>', '', body).strip()
        return '[系统消息] ' + txt if txt else '[系统消息]', False
    if t == 49:
        title = _xml('title', body)
        sub = packed_sub
        if not sub:
            try:
                sub = int(_xml('type', body))
            except Exception:
                sub = 0
        if sub == 57:  # 引用
            quoted = _xml('content', re.search(r'<refermsg>(.*?)</refermsg>', body, re.S).group(1)) if '<refermsg>' in body else ''
            disp = _xml('displayname', body)
            return '[引用%s] %s' % ('·' + disp + '：' + quoted[:30] if quoted else '', title), True
        if sub == 6:
            return '[文件：%s]' % title, False
        if sub in (5, 1):
            return '[链接：%s]' % title, False
        if sub in (33, 36):
            return '[小程序：%s]' % title, False
        if sub == 51:
            return '[视频号：%s]' % title, False
        if sub == 19:
            return '[聊天记录：%s]' % title, False
        if sub == 2000:
            return '[转账]', False
        return '[卡片：%s]' % title if title else '[卡片消息]', False
    return '[类型%d]' % t, False


# ---------------- 名字解析 ----------------

def build_namebook(db):
    """username -> 显示名（备注>昵称>微信号），以及反向索引。"""
    con = db.open('contact/contact.db')
    name_of = {}
    index = []  # (各种可匹配文本小写, username)
    if con:
        for row in con.execute("select username,alias,remark,nick_name,local_type from contact"):
            un, alias, remark, nick, lt = [s(x) for x in row[:4]] + [row[4]]
            disp = remark or nick or alias or un
            name_of[un] = disp
            for cand in (remark, nick, alias, un):
                if cand:
                    index.append((cand.lower(), un))
    return name_of, index


def session_ts(db):
    """username -> 会话最近活跃时间（用于重名消歧：优先选你最近在聊的那个）。"""
    con = db.open('session/session.db')
    ts = {}
    if con:
        try:
            for r in con.execute('select username,sort_timestamp from SessionTable'):
                ts[s(r[0])] = r[1] or 0
        except Exception:
            pass
    return ts


def _label(name_of, un, con_contact=None):
    """给候选人一个能区分的标签：显示名（微信号/昵称）。"""
    return name_of.get(un, un)


def resolve_target(db, query):
    """把用户给的名字解析成 username。重名时选会话最近活跃的那个，仍无法区分则返回候选。"""
    name_of, index = build_namebook(db)
    q = query.strip().lower()
    ts = session_ts(db)

    def pick(unames):
        unames = list(dict.fromkeys(unames))
        if not unames:
            return None
        if len(unames) == 1:
            return unames[0]
        # 有会话记录的优先，按最近活跃排序
        ranked = sorted(unames, key=lambda u: ts.get(u, -1), reverse=True)
        top = ranked[0]
        # 最活跃的那个确实有会话（别人都没有）→ 直接用
        if ts.get(top, 0) > 0 and (len(ranked) == 1 or ts.get(ranked[1], 0) < ts.get(top, 0)):
            return top
        return ranked  # 仍然分不清，交回候选列表

    # 1) 直接给 wxid / 群 / 公众号 id
    if query.startswith('wxid_') or query.endswith('@chatroom') or query.startswith('gh_') or query.endswith('@openim'):
        return query, name_of.get(query, query), name_of
    # 2) 精确匹配（备注/昵称/微信号）
    exact = [un for key, un in index if key == q]
    r = pick(exact)
    if isinstance(r, str):
        return r, name_of.get(r, r), name_of
    if isinstance(r, list):
        return None, [name_of.get(u, u) + '（' + u + '）' for u in r[:8]], name_of
    # 3) 模糊包含
    fuzzy = [un for key, un in index if q in key]
    r = pick(fuzzy)
    if isinstance(r, str):
        return r, name_of.get(r, r), name_of
    if isinstance(r, list):
        return None, [name_of.get(u, u) + '（' + u + '）' for u in r[:8]], name_of
    return None, None, name_of


# ---------------- 会话列表 ----------------

def is_private(username):
    if username.endswith('@chatroom'):
        return False
    if username.startswith('gh_'):
        return False
    if username in ('filehelper', 'weixin', 'medianote', 'floatbottle', 'fmessage', 'newsapp'):
        return False
    if username.endswith('@openim'):
        return True  # 企业微信联系人，当私聊
    if username.startswith(('brandsessionholder', 'brandservicesessionholder', 'notifymessage', 'opencustomerservicemsg')):
        return False
    return True


def kind_of(username):
    if username.endswith('@chatroom'):
        return 'group'
    if username.startswith('gh_') or username.startswith(('brandsessionholder', 'brandservicesessionholder')):
        return 'official'
    return 'private'


def cmd_sessions(db, only_unread, include_all, limit=40):
    con = db.open('session/session.db')
    if not con:
        return {'ok': False, 'msg': '打不开 session 库'}
    name_of, _ = build_namebook(db)
    rows = con.execute(
        "select username,unread_count,last_timestamp,last_msg_sender,last_sender_display_name,summary,last_msg_type "
        "from SessionTable order by sort_timestamp desc")
    out = []
    for r in rows:
        un = s(r[0]); unread = r[1] or 0; ts = r[2] or 0
        sender = s(r[3]); disp = s(r[4]); summary = s(r[5])
        if only_unread and unread <= 0:
            continue
        if not include_all and not is_private(un):
            continue
        out.append({
            'username': un,
            'name': name_of.get(un, disp or un),
            'kind': kind_of(un),
            'unread': unread,
            'ts': ts,
            'preview': summary,
            'sender_name': disp,
        })
        if len(out) >= limit:
            break
    return {'ok': True, 'sessions': out}


# ---------------- 读某会话 ----------------

def cmd_read(db, query, n, include_all):
    un, disp, name_of = resolve_target(db, query)
    if un is None:
        if isinstance(disp, list) and disp:
            return {'ok': False, 'msg': '有多个联系人符合「%s」，请说得更具体' % query, 'candidates': disp}
        return {'ok': False, 'msg': '通讯录里没找到「%s」' % query}
    is_group = un.endswith('@chatroom')
    if is_group and not include_all:
        return {'ok': False, 'msg': '「%s」是群聊；要读群聊消息请加 --all' % disp, 'group': True}
    table = 'Msg_' + hashlib.md5(un.encode()).hexdigest()
    con = None
    for c in db.open_all_message():
        has = c.execute("select count(*) from sqlite_master where type='table' and name=?", (table,)).fetchone()
        if has and has[0]:
            con = c; break
    if con is None:
        return {'ok': True, 'name': disp, 'username': un, 'is_group': is_group, 'messages': [],
                'msg': '还没有和「%s」的本地聊天记录' % disp}
    n2i = {row[0]: s(row[1]) for row in con.execute('select rowid,user_name from Name2Id')}
    # 识别账号本人：Name2Id 里 is_session=0 的那个；取不到就用账号目录名兜底
    me = None
    try:
        for row in con.execute('select user_name from Name2Id where is_session=0 limit 1'):
            me = s(row[0])
    except Exception:
        pass
    if not me:
        acc = os.path.basename(os.path.dirname(db.dbroot))  # wxid_xxx_yyyy
        m = re.match(r'(wxid_[0-9a-zA-Z]+)_[0-9a-f]+$', acc)
        me = m.group(1) if m else acc
    rows = list(con.execute(
        'select local_type,real_sender_id,create_time,message_content from "%s" order by sort_seq desc limit ?' % table,
        (n,)))
    rows.reverse()
    msgs = []
    for lt, rsid, ct, content in rows:
        sender_un = n2i.get(rsid, '')
        who = 'me' if sender_un and sender_un == me else 'them'
        text, real = render(lt, content, is_group)
        sender_disp = ''
        if is_group and who == 'them':
            sender_disp = name_of.get(sender_un, '') or sender_un
        msgs.append({'who': who, 'sender': sender_disp, 'ts': ct, 'type': lt, 'text': text})
    return {'ok': True, 'name': disp, 'username': un, 'is_group': is_group, 'me': me, 'messages': msgs}


# ---------------- 搜索 ----------------

def cmd_search(db, kw, n):
    name_of, _ = build_namebook(db)
    # 反查 Msg 表 -> username
    hits = []
    for con in db.open_all_message():
        tables = [s(x[0]) for x in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
        md5map = {}
        for un in name_of:
            md5map['Msg_' + hashlib.md5(un.encode()).hexdigest()] = un
        for t in tables:
            un = md5map.get(t)
            if not un or not is_private(un):
                continue
            try:
                for lt, rsid, ct, content in con.execute(
                        'select local_type,real_sender_id,create_time,message_content from "%s" where local_type=1 order by sort_seq desc limit 300' % t):
                    text = _unz(content)
                    if kw.lower() in text.lower():
                        hits.append({'name': name_of.get(un, un), 'ts': ct, 'text': text.strip()[:200]})
            except Exception:
                pass
    hits.sort(key=lambda x: x['ts'], reverse=True)
    return {'ok': True, 'hits': hits[:n]}


# ---------------- 入口 ----------------

def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return
    cmd = a[0]
    b = lambda x: base64.b64decode(x).decode('utf-8')
    d, dbroot = active_account()
    acc = os.path.basename(d)

    if cmd == 'who':
        keys = load_keys(dbroot)
        ready = all(k in keys for k in ('message/message_0.db', 'contact/contact.db', 'session/session.db'))
        print(json.dumps({'ok': True, 'account': acc, 'dbroot': dbroot, 'keys_ready': ready,
                          'db_count': len(keys)}, ensure_ascii=False))
        return
    if cmd == 'keys':
        keys = load_keys(dbroot, rescan='--rescan' in a)
        print(json.dumps({'ok': bool(keys), 'account': acc, 'db_count': len(keys),
                          'dbs': sorted(keys.keys())}, ensure_ascii=False))
        return

    keys = load_keys(dbroot, rescan='--rescan' in a)
    if not keys:
        print(json.dumps({'ok': False, 'msg': '拿不到数据库密钥：请确认微信正在运行且已登录（wxread keys --rescan 可重试）'}, ensure_ascii=False))
        return
    db = DB(dbroot, keys)
    try:
        inc = '--all' in a
        if cmd == 'unread':
            r = cmd_sessions(db, only_unread=True, include_all=inc)
        elif cmd == 'recent':
            nums = [x for x in a[1:] if x.isdigit()]
            r = cmd_sessions(db, only_unread=False, include_all=inc, limit=int(nums[0]) if nums else 30)
        elif cmd == 'read':
            args = [x for x in a[1:] if not x.startswith('--')]
            name = b(args[0])
            nums = [x for x in args[1:] if x.isdigit()]
            r = cmd_read(db, name, int(nums[0]) if nums else 20, inc)
        elif cmd == 'search':
            args = [x for x in a[1:] if not x.startswith('--')]
            nums = [x for x in args[1:] if x.isdigit()]
            r = cmd_search(db, b(args[0]), int(nums[0]) if nums else 20)
        else:
            r = {'ok': False, 'msg': '未知命令 ' + cmd}
        print(json.dumps(r, ensure_ascii=False))
    finally:
        db.close()


if __name__ == '__main__':
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        import traceback
        print(json.dumps({'ok': False, 'msg': '读取出错', 'err': traceback.format_exc()[-1200:]}, ensure_ascii=False))
