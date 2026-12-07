# company — 把老板（用户）和各个会话当成一家公司来管理

- **员工手册**：`~/.claude/skills/company/SKILL.md`（所有会话都能看到）；会话台网页会话的系统说明里也写了一句公司规矩。
- **boss**（员工用，`~/.local/bin/boss` → 本目录）：`boss ask`（请示，进总控台「待我处理」，老板回复自动推回员工）、
  `boss fyi`（知会）、`boss done`（完成汇报）、`boss ls`。经 ~/claude-ui/run/ui.sock 调会话台后台的 /api/company/*。
- **company-report**：按员工当天的真实工作记录（会话 jsonl）用 haiku 代写日报，sonnet 汇总公司日报；周报、月报由日报汇总。
  会话台哨兵（~/claude-ui/bin/watchd）北京时间每天 22:30 / 周日 23:00 / 月底 23:30 自动跑；日志 ~/claude-ui/run/company/report.log。
- **数据**：~/claude-ui/run/company/（inbox.json 请示和动态，reports/<daily|weekly|monthly>/<键>/<会话id>.md，_company.md 是公司汇总，
  read.json 已读，schedule.json 定时进度）。
- **总控台**（会话台 /tasks）四个页签：待我处理 / 任务 / 员工（按部门 = 侧栏文件夹）/ 汇报。
