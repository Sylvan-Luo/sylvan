# wxcrypt — 微信 4.x 本地数据库（SQLCipher 4：AES-256-CBC + HMAC-SHA512，页 4096，保留区 80）解密成普通 SQLite 文件
# 在用户 Windows 电脑上运行。密钥只留在这台电脑上（keys.json），不外传。
import os, hashlib, hmac, struct
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PAGE = 4096
RESERVE = 80
HDR = b'SQLite format 3\x00'


def mac_key(enc_key, salt):
    return hashlib.pbkdf2_hmac('sha512', enc_key, bytes(b ^ 0x3a for b in salt), 2, 32)


def derive(master, salt):
    return hashlib.pbkdf2_hmac('sha512', master, salt, 256000, 32)


def page_ok(mk, page, pgno):
    off = 16 if pgno == 1 else 0
    want = page[PAGE - 64:]
    return hmac.new(mk, page[off:PAGE - 64] + struct.pack('<I', pgno), hashlib.sha512).digest() == want


def check_key(enc_key, first_page):
    return page_ok(mac_key(enc_key, first_page[:16]), first_page, 1)


def dec_page(enc_key, page, pgno):
    off = 16 if pgno == 1 else 0
    iv = page[PAGE - RESERVE:PAGE - RESERVE + 16]
    d = Cipher(algorithms.AES(enc_key), modes.CBC(iv)).decryptor()
    plain = d.update(page[off:PAGE - RESERVE]) + d.finalize()
    return (HDR if pgno == 1 else b'') + plain + b'\x00' * RESERVE


def read_shared(path):
    with open(path, 'rb') as fp:
        return fp.read()


def wal_pages(wal):
    """WAL 里已提交的最新页：{页号: 密文页}，以及提交后的总页数（没有有效帧时为 None）。"""
    if len(wal) < 32:
        return {}, None
    magic, ver, psz, seq, s1, s2 = struct.unpack('>IIIIII', wal[:24])
    if magic not in (0x377f0682, 0x377f0683) or psz != PAGE:
        return {}, None
    pend = {}; done = {}; dbsize = None
    pos = 32
    while pos + 24 + PAGE <= len(wal):
        pgno, commit, fs1, fs2 = struct.unpack('>IIII', wal[pos:pos + 16])
        if fs1 != s1 or fs2 != s2 or pgno == 0:
            break
        pend[pgno] = wal[pos + 24:pos + 24 + PAGE]
        if commit:
            done.update(pend); pend = {}; dbsize = commit
        pos += 24 + PAGE
    return done, dbsize


def decrypt_db(src, dst, enc_key):
    """把 src（连同 src-wal）解密写到 dst。返回页数。校验首页，不对则抛 ValueError。"""
    main = read_shared(src)
    try:
        wal = read_shared(src + '-wal')
    except OSError:
        wal = b''
    over, dbsize = wal_pages(wal)
    n = len(main) // PAGE
    if dbsize:
        n = dbsize
    salt = main[:16]
    mk = mac_key(enc_key, salt)
    out = bytearray()
    bad = 0
    for pgno in range(1, n + 1):
        pg = over.get(pgno)
        if pg is None:
            pg = main[(pgno - 1) * PAGE:pgno * PAGE]
        if len(pg) < PAGE:
            out += b'\x00' * PAGE; continue
        if pgno == 1 and pg[:16] != salt and pgno in over:
            pass
        if pgno == 1 and not page_ok(mk, pg, 1):
            raise ValueError('密钥和数据库对不上：' + src)
        out += dec_page(enc_key, pg, pgno)
    tmp = dst + '.tmp'
    with open(tmp, 'wb') as fp:
        fp.write(out)
    os.replace(tmp, dst)
    return n
