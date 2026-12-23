# wechat-read

直接从微信 4.x（Weixin.exe）本地数据库读消息，拿到带完整正文、发送人、时间、类型的真实消息。
命令 `~/tools/wechat-read/wxr`，经 `tsx sh mac` 在用户 Windows 笔记本上跑 `win/wxread.py`。

和 `wechat`（`wx`，截图+OCR 的实时提醒/代发）互补：**要准确、要全文、要历史就用 `wxr`**。

## 用法（mini 上）
```
wxr who                   当前登录账号、密钥是否就绪
wxr unread [--all]        未读会话（默认只私聊；--all 含群聊/公众号）
wxr recent [N] [--all]    最近 N 个会话一览（默认 30）
wxr read 名字 [N] [--all]  读某会话最近 N 条（默认 20）。名字=备注/昵称/微信号/wxid
wxr search 关键词 [N]      在私聊文字消息里搜（默认 20 条命中）
wxr keys [--rescan]       扫描/校验数据库密钥（一般自动，不用手动）
wxr raw <子命令> …         透传给 wxread，输出原始 JSON（调试）
```
- `我：…` = 用户自己发的；`对方名：…` = 对方；群聊每条标发送人。
- 非文字渲染：`[图片]`、`[语音 N 秒]`、`[视频]`、`[动画表情]`、`[引用·某人：…] 正文`、
  `[链接：标题]`、`[文件：名]`、`[名片：昵称]`、`[位置：地点]`、`[小程序：标题]`、`[系统消息]…`。
- 重名（多个联系人同备注）时选"会话最近活跃"的那个；仍分不清会列候选。

## 原理
微信 4.x 的库是 SQLCipher 4（AES-256-CBC + HMAC-SHA512，页 4096，保留区 80，每库一把密钥）。
- **取密钥**：微信自己进程内存里有 `com.Tencent.WCDB.Config.Cipher` 对象，密钥 blob 被一个固定异或掩码
  混淆。`wxread.py` 扫内存定位对象（名字串 → `[指针,长度]` 结构 → 配置对象 → blob），异或解码得到
  `x'<64位hex密钥><32位hex盐>'`，再用每个 .db 首页做 HMAC 校验确认匹配。方案参考社区 fangbm/wxdb、
  TANGandXUE/wcdb-key-tool。密钥缓存在笔记本 `%LOCALAPPDATA%\ClaudeWx\wx_keys.json`（按账号分），
  **只留在笔记本，不外传**；失效自动重扫。
- **读消息**：把需要的库连同 `-wal` 复制出来（避免边写边读）→ `wxcrypt.py` 解密成普通 SQLite →
  查询 → 用完删临时目录。
- **数据结构**：
  - `message/message_*.db`：每个会话一张 `Msg_<md5(对方username)>` 表；`message_content` 是文字或 zstd
    压缩的 XML；`local_type` 打包成 `(子类型<<32)|基础类型`；`real_sender_id` 经本库 `Name2Id`
    行号映射到 wxid，`Name2Id.is_session=0` 的那个是账号本人。
  - `contact/contact.db` `contact` 表：username→备注/昵称/微信号，用来显示名和反查。
  - `session/session.db` `SessionTable`：会话列表、未读数、预览、最近时间。
- 当前账号：读 `%APPDATA%\Tencent\xwechat\config\*.ini` 得数据目录，取消息库最近修改的 `wxid_*` 账号。

## 依赖和前提
- 笔记本（mac1）：Python 3.10 + 用户级 pip 包 `cryptography`、`zstandard`（`wxread`/`wxcrypt` 用）。
- 微信在笔记本上**运行且已登录**（取密钥要读它的进程内存；没运行 `wxr who` 会提示未就绪）。
- mini↔笔记本通道可用（会话台窗口或任一 ClaudeHub 命令窗口）。
- 代码由 `wxr` 按内容哈希自动同步到 `%LOCALAPPDATA%\ClaudeWx`（`win/wxread.py`、`win/wxcrypt.py`），不要直接改那边。

## 排查
- `wxr who` 显示"未就绪"或读报"拿不到数据库密钥"：确认微信在跑且已登录，再 `wxr keys --rescan`。
  一直失败多半是微信大版本更新改了内存结构（Config.Cipher 偏移变了），要更新 `win/wxread.py` 里
  `_scan_keys` 的偏移/掩码（参考最新社区项目）。
- 读某人返回"还没有本地聊天记录"：确实没聊过，或名字解析到了同名的另一个人——用 `wxr read wxid_xxx`
  直接指定，或 `wxr raw read <base64名字>` 看解析到谁。
- 读到的最新消息差一两条：刚到还没落库，等一两秒再读。

## 注意
- 只读本人、本机账号的数据库，不改任何微信数据，不取登录凭证，不做注入。
- 群聊能读；**发送**一律不碰群（见 wechat-reply / wechat）。
- 密钥、聊天内容都是隐私：不写进仓库、不发到外部服务。

## 语音消息转文字（2026-12-09）
`~/tools/wechat-read/wxvoice 名字 [N]`：取某私聊最近 N 条语音（media_0.db 的 VoiceInfo，微信 4.x 格式 `#!OPUS_RAW_V1`+3 字节头+[2 字节小端长度+opus 包]），
用 ~/.venvs/wxvoice（PyAV）解码成 48k wav，再用 ~/.venvs/callcue 的 mlx-whisper（large-v3-turbo，先降到 16k）转文字。只读、本人账号。

## 双开（2026-12-23）
`wxr --acct 2 …` 读副号；不写就是主号。号码和认号办法见 `~/tools/wechat/README.md`「双开」一节。12-23 以前是读“最近有新消息的那个数据目录”，现在固定按号读。
