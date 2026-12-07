# Sylvan 的 Claude Skills

我和 Claude Code 一起做出来、日常在用的 skill 和小工具，共 14 个。
每个目录 `skills/<名字>/` 里：`SKILL.md` 是给 Claude 看的技能说明（什么时候用、怎么用），其余是这个 skill 用到的脚本、模板和说明文档。

> 本仓库由 `skills-sync` 从我本机的工具箱自动同步（最近一次：2026-12-06），请不要直接在 GitHub 上改——改了会被下次同步覆盖。
> 发布前会自动把用户名、电脑名、IP、邮箱等换成 `<WinUser>`、`<LAPTOP>` 之类的占位符。

## 目录

| 名字 | 类型 | 做什么 / 什么时候用 |
|---|---|---|
| [browser-tidy](skills/browser-tidy/) | skill | 浏览器标签/窗口收纳：防止各个会话在用户电脑的专用 Chrome（pcweb）里越开越多。用户说“浏览器窗口太多了”“标签太乱”“把没用的网页关了”“这个网页别关/帮我留着”“整理一下浏览器”时用；任何会话用 pcweb 干完活、或需要某个页面长期留着时也要按这里的规矩做（用完 pcweb done，要留就 pcweb pin）。 |
| [client-comm](skills/client-comm/) | skill | 客户沟通手册（公司后勤组维护）：以公司或老板马达的名义跟客户、合作方、招聘方、陌生人沟通时的称呼、礼貌、结构和各平台话术（微信、BOSS 直聘等招聘平台、邮件、各平台私信、群聊、英文沟通）。给客户/对外的人发任何消息之前读；用户说“话术”“怎么跟客户说”“回客户”“写开场白/跟进消息”时也用。替老板回熟人朋友家人私聊不用这个（用 wechat-reply）。 |
| [company](skills/company/) | skill + 工具 | 公司员工手册（每个会话都是老板马达公司里的员工，必读）：公司三层（老板→组长→员工）、什么事要正式请示（boss ask）、怎么汇报进展和完成（boss fyi / boss done）、日报周报月报和绩效考核怎么来、怎么长期盯消息、公共红线。接到任务、需要拍板、做完一件事、要汇报时都按这里做；老板说“总控台”“请示”“汇报”“日报/周报/月报”“员工”“公司”“组长”“绩效”时也用。组长另读同目录的 LEADER.md（组长手册）。 |
| [desk](skills/desk/) | skill + 工具 | 用户 Windows 电脑的桌面整理助手（命令 desk）。用户说“整理桌面”“桌面太乱”“把桌面文件归类”“大文件夹挪到 D 盘留快捷方式”“桌面上的 XX 放哪了”“桌面图标排整齐”“撤销刚才的整理”时用；以及任何会话要把做好的笔记、报告、PDF、作业、程序送到用户电脑上时——用 desk put 放进桌面对应的类别文件夹，不要直接 tsx push 到桌面根目录。 |
| [latex-pdf](skills/latex-pdf/) | skill + 工具 | 生成排版精美的 PDF（中文为主）：把 Markdown / Word / HTML / LaTeX 先转 LaTeX、套用户认可的模板（深蓝封面横幅、彩色定义/结论/原话/易错框、两栏选择题），再用 XeLaTeX 编译。用户说“做成 PDF”“生成 PDF”“导出好看的 PDF”“排版成讲义/笔记/复习资料/报告”“用 LaTeX 排一下”“套那个模板”时用。 |
| [pc-remote](skills/pc-remote/) | skill + 工具 | 远程操作用户自己的 Windows 电脑（也管笔记本合盖睡着、连不上时怎么等它回来再接着做）：截屏看屏幕、点鼠标/敲键盘（pcctl），控制笔记本上已登录教学网/高顿等网站的专用 Chrome、读网页/执行 JS/网页截图（pcweb），在 GPU 台式机上跑 PowerShell（gpups）。用户说“看看我屏幕”“帮我点一下”“在我电脑浏览器里打开/读一下 XX 网页”“在台式机上跑”时用。 |
| [pku-homework](skills/pku-homework/) | skill + 工具 | 北大教学网（course.pku.edu.cn / Blackboard）作业：查有哪些作业没交、什么时候截止，下载作业要求和附件，帮用户做作业，并在用户同意后提交到教学网、核对是否交上。用户说“教学网”“作业”“有什么作业没交”“帮我做/写/完成 XX 课的作业”“把作业交了/提交作业”“作业截止”时用。 |
| [research-method](skills/research-method/) | skill + 工具 | 多 agent 研究方法：做科研、推导、计算、证明、统计/实证结论、方案取舍、文献综述、复杂分析等困难问题时，用多个 agent 独立求解交叉验证、两方辩论+裁判、或拆分协作+复核，防止单个 agent 漏情况、算错、自圆其说。用户说“用研究方法 skill”“多个 agent 一起做/互相检查”“让两个 agent 辩论”“交叉验证一下”“严谨一点/别算错/再核实”“这个结论靠不靠谱”“拆开分工做这个大问题”时用；重要结论交给用户之前、单个 agent 把握不大时也应主动用（轻量版）。 |
| [skills-sync](skills/skills-sync/) | skill + 工具 | 把用户自己做的 skill / 工具同步到 GitHub 公开仓库 Sylvan-Luo/sylvan（自动脱敏+隐私扫描）。用户说“传到 GitHub”“同步 skill 仓库”“GitHub 上的 skill 更新一下”“skill 仓库”时用；新建或修改任何工具/skill 后也要确认它已同步。 |
| [toolbox](skills/toolbox/) | skill | 用户的工具箱总管。用户要“做一个工具 / 脚本 / 模板 / 自动化”、改进或修复已有工具、问“有哪些工具”、或者要做的事可能已经有现成工具时，先读这个。目录在 ~/tools，登记表 ~/tools/README.md。 |
| [wechat](skills/wechat/) | skill + 工具 | 用户的微信（Windows 笔记本上的微信 4.x）：看谁私聊了我、读某个好友的最近消息、给某个好友发/回微信、发文件、按微信号/手机号加好友，以及微信私聊提醒（会话台网页右上角）不工作时排查。用户说“微信”“谁给我发消息了”“给 X 发微信/回复 X”“读一下 X 的消息”“发个文件给 X”“加一下这个微信号/手机号”“微信提醒没反应”时用。群聊一律不发。 |
| [wechat-read](skills/wechat-read/) | skill + 工具 | 直接从微信后台数据库准确读取用户的私聊/群聊消息（Windows 笔记本上的微信 4.x）。想准确知道"别人给我发了什么""某人最近说了啥""读一下 X 的完整聊天记录""谁有未读""在聊天记录里搜 XX"时用——它解密本地数据库，拿到的是带完整正文、发送人、时间、消息类型（文字/图片/语音/引用/链接/文件等）的真实消息，比截图 OCR 准得多。只读本人账号、本机数据。 |
| [wechat-reply](skills/wechat-reply/) | skill + 工具 | 替用户给微信好友「说人话」地回复——先读准对方到底说了啥/要啥，再写一条像用户本人发的、真正给到对方需要的东西或正面回应对方的话，确认后用已验证的通道发出去。用户说"回复 X""给 X 回个微信""帮我回他""替我答复 XX""微信上回一下 XX"时用。只回私聊，群聊不发。 |
| [wxbot](skills/wxbot/) | skill + 工具 | 手机接入 Claude：用户在微信里把 Claude 当联系人聊天（微信 ClawBot 通道，命令 wxbot），以及手机 Claude 应用的 Remote Control 常驻服务。用户说“微信里的 Claude / 微信机器人没反应、不回了”“重新扫码绑定微信机器人”“手机上连不上 mini / Claude 应用里看不到 Mac mini”时用；任何会话要把消息或文件发到用户手机微信时（“做完了微信告诉我”“发到我微信/手机上”）也用它的 wxbot send / sendfile。注意和 wechat 技能区分：wechat 是操作用户自己的微信号给别人发消息，这个是用户和 Claude 之间的专用通道。 |

## 怎么用到自己的 Claude Code 里

```bash
git clone https://github.com/Sylvan-Luo/sylvan.git ~/sylvan-skills
# 只装技能说明（Claude 会在相关任务里自动调用）：
ln -s ~/sylvan-skills/skills/<名字> ~/.claude/skills/<名字>
```

大多数 skill 原本运行在「一台 Mac mini + 用户自己的 Windows 电脑」的环境里（经 ClaudeHub 的 `tsx` 在用户电脑上执行命令），
脚本里的路径默认是 `~/tools/<名字>/`。拿去用时请先读各目录下的 `README.md`，按自己的环境改路径和前提条件。

## 维护方式

- 本机：代码在 `~/tools/<名字>/`（git 仓库），技能说明在 `~/.claude/skills/<名字>/SKILL.md`，登记表 `~/tools/README.md`。
- 每次新建或修改 skill、在工具箱提交后，运行 `skills-sync` 同步到这里。
- 同步时会做隐私扫描（IP、邮箱、电脑名、手机号、密钥、密码等），有命中就拒绝推送。
