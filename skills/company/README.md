# company — 把老板（用户）和各个会话当成一家公司来管理

- **员工手册**：`~/.claude/skills/company/SKILL.md`（所有会话都能看到）；会话台网页会话的系统说明里也写了一句公司规矩。
- **boss**（员工用，`~/.local/bin/boss` → 本目录）：`boss ask`（请示，进总控台「待我处理」，老板回复自动推回员工）、
  `boss fyi`（知会）、`boss done`（完成汇报）、`boss ls`。经 ~/claude-ui/run/ui.sock 调会话台后台的 /api/company/*。
- **company-report**：按员工当天的真实工作记录（会话 jsonl）用 haiku 代写日报，sonnet 汇总公司日报；周报、月报由日报汇总。
  会话台哨兵（~/claude-ui/bin/watchd）北京时间每天 22:30 / 周日 23:00 / 月底 23:30 自动跑；日志 ~/claude-ui/run/company/report.log。
- **数据**：~/claude-ui/run/company/（inbox.json 请示和动态，reports/<daily|weekly|monthly>/<键>/<会话id>.md，_company.md 是公司汇总，
  read.json 已读，schedule.json 定时进度）。
- **总控台**（会话台 /tasks）四个页签：待我处理 / 任务 / 员工（按部门 = 侧栏文件夹）/ 汇报。

## 组长层 + 绩效（2026-12-07）
- 小组 = 会话台里**有组长的文件夹**（folders.json 里 `leader` 字段；`POST /api/company/setleader {id, leader}` 设置）。
  现在三组：日常事务组、量化组、外快商务组，各有一个「组长 · X」会话。名单记在 `~/claude-ui/run/company/groups.json`。
- 组员的 `boss ask` 先到组长（status=leader），组长 `boss reply` 自己答复或 `boss escalate` 加意见转老板；
  组长 2 小时（加急 30 分钟）没处理，服务端自动转老板。`boss done` 推给组长验收，组长可 `boss redo` 打回。
- 组长命令：team / reply / escalate / redo / assign / hire / fire / score / mark / report（见 `boss -h`，手册 ~/.claude/skills/company/LEADER.md）。
- 绩效：组长每天打 5 项分 → `run/company/perf/<日期>.json`；状态 ⭐/⚠ → `perf/status.json`；成本（token 当量）由 company-report daily 写
  `perf/cost-<日期>.json`；老板在总控台对完成汇报 验收/点赞/打回（`/api/company/feedback`）。`GET /api/company/perf?period=daily|weekly|monthly&key=`
  出绩效表、小组排行、周/月优秀员工。总控台：员工页按组显示（组长在上），汇报页有「汇报 / 绩效表 / 小组排行」，可直接用 `/tasks#perf`、`/tasks#rank`。
- 时间表（watchd，北京时间）：22:30 员工日报 → 23:00 叫醒组长打分、交组日报（`_group_<组id>.md`）→ 23:50 `company-report summary` 重写公司日报；
  周一 00:30 后出上周周报，每月 1 号出上月月报（都含组日报和绩效）。

## 组内交流 / 后勤组（2026-12-07）
- `boss peer / share / board`：同组同事互发消息（每人每天 12 条、每对 4 条）和组内交流板（run/company/groups/<组id>-board.json）。
- 后勤组：folders.json 里 `support: true` 的小组（`/api/company/setleader {id, leader, support:true}`）。任何员工 `boss help "…"` → 工单
  （run/company/groups/help.json）推给后勤组长；后勤组可以给全公司任何会话 `boss peer`，任何人都能回后勤组的人。
- 全员自动允许：~/claude-ui/bin/auto-allow，run/auto-allow.json `"all": true`；涉及钱和大破坏的（HOLD 正则）留给老板，全员模式只“允许一次”。
- 客户沟通手册：~/.claude/skills/client-comm/SKILL.md（后勤组维护）。
