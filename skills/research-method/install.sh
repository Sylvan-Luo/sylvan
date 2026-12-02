#!/bin/bash
# 把研究方法工作流软链接到 ~/.claude/workflows/，Workflow 工具按名字（research-crosscheck 等）找到它们
set -e
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.claude/workflows
for f in "$here"/workflows/*.js; do ln -sf "$f" ~/.claude/workflows/; echo "已链接 $(basename "$f")"; done
