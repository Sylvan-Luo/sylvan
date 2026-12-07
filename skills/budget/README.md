# budget —— Claude 每周额度预算

`budget`（全公司）、`budget <组>`、`budget --json`、`budget set 组=% ... --reserve 8`、`budget alert`（哨兵用）。
读 ~/claude-ui/run/rate.json、groups.json、/api/sessions（归组）、~/.claude/projects/**/*.jsonl（usage，增量扫描，缓存 ~/.cache/budget/）。
预算 ~/claude-ui/run/company/budget.json，说明 ~/claude-ui/run/company/budget.md。只读，不改会话台。
