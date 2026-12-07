---
name: browser-tidy
description: 浏览器标签/窗口收纳：防止各个会话在用户电脑的专用 Chrome（pcweb）里越开越多。用户说“浏览器窗口太多了”“标签太乱”“把没用的网页关了”“这个网页别关/帮我留着”“整理一下浏览器”时用；任何会话用 pcweb 干完活、或需要某个页面长期留着时也要按这里的规矩做（用完 pcweb done，要留就 pcweb pin）。
---

# 浏览器收纳（专用 Chrome 的标签管理）

代码在 pcweb 里（`~/tools/pc-remote/pcweb`，说明见 `~/tools/pc-remote/README.md`「标签收纳」）。只管 pcweb 控制的
**专用 Chrome**（%LOCALAPPDATA%\ClaudeChrome）；用户日常的 Chrome 管不到。

## 每个用浏览器的会话都要遵守
1. **复用，不要乱开**：换网址用 `pcweb open URL`（在本会话当前标签里打开），不要每次 `pcweb new`。
   真要并排两个页面才 `new`；本会话没标记保留的标签超过 3 个（`PCWEB_MAX`）时，`new` 会自动关掉最旧的。
2. **用完就收**：浏览器这部分活干完，执行 `pcweb done`（关掉本会话所有没标记保留的标签）。
   单个页面用完 `pcweb close`。
3. **pin / unpin / close 一律用 ID 前缀**（`pcweb tabs` 里花括号那 8 位），不用序号：序号会随标签增减变，按序号会误动别人的标签
   （已经出过误取消别人保留的事）。纯序号指到别人的/别人 pin 的标签会被拒绝；保留标记的每次改动记在 `sess\pins.log`，误删可查回原备注。
3½. **要留就标记**：后面还要接着用、或者交给用户看的页面：`pcweb pin [序号|ID前缀] "备注：为什么留"`（不写目标就是当前标签）。
   用户说“这个别关 / 帮我留着”：`pcweb pin <那个标签> "用户要留" --user`。不再需要了 `pcweb unpin …`。
4. 不要用 `tsx sh mac 'start https://…'` / `Start-Process https://…` 在用户默认浏览器里开网页（那些标签谁也管不了），一律走 pcweb。
   也不要拿 `PCWEB_ID` / `PCWEB_TAB` 去操作别的会话的标签（30 分钟内有人用过的会被拒绝，见 pc-remote 技能）。
   专用 Chrome 的新窗口/弹窗会被前台守护压到最底层、不许抢老板的前台；要给老板看的页面用 `pcweb front`。

5. **老板 2026-12-07 的要求**：专用 Chrome 里的窗口全归员工管，老板不收拾。打开新窗口前先关掉自己不用的旧窗口；
   pin 只给真要留的页面，事情办完（比如老板已经登录好了）立刻 `pcweb unpin`。
6. **需要老板登录/扫码**：`pcweb front` 把页面调到前台 + `pcweb pin "等老板登录 XX"` + 在总控台 `boss ask "【需要你登录】…"`
   （不要只写在聊天里）。老板回复后核实是否真的登上；没登上就 `pcweb front` 再 `boss ask --urgent "【还没登录上】…"`。详见 company 技能 3⁹。

## 自动的部分（不用管，知道就行）
- 会话台哨兵每 10 分钟回收一次：**30 分钟**没碰过、没标记保留的员工标签自动关（watchd 里 `PCWEB_IDLE_H=0.5 pcweb tidy`）。
- 点链接弹出的新标签自动归开它的那个会话，`done` 时一起关。
- 会话结束时，SessionEnd 钩子（`~/.local/bin/pcweb-end`，写在 ~/.claude/settings.json）在后台替它 `pcweb done`。
- 每次有人调 pcweb，顺带（10 分钟最多一次）回收：闲置超过 3 小时（`PCWEB_IDLE_H`）的会话的标签、无主的空白页。
  长时间不碰浏览器但还要那个页面（比如等用户回复几小时）→ 先 `pin`。
- **永远不关**：标记保留的；保活网站每个留一个（`sess\keepsites.txt`，默认教学网，保活计划任务要用）；最后一个标签。

## 用户要整理时
```
pcweb tabs                  # 全部标签：归属哪个会话、闲置多久、📌 是否保留
pcweb pins                  # 标记保留的清单（谁标的、备注）
pcweb tidy --dry            # 看会回收什么
pcweb tidy                  # 立即回收闲置会话的标签和空白页
pcweb tidy --unowned --dry  # “无主”标签（用户自己开的、旧工具开的）——先给用户看清单，用户同意再去掉 --dry
```
无主标签可能是用户自己开的，**自动规则从不关它们**，只在用户同意后用 `--unowned` 关。
