#!/bin/zsh -l
# 手机 Claude 应用的 Remote Control 常驻服务（LaunchAgent com.user.claude-rc，经 claude-ui-host 启动以带上磁盘访问权限）。
# 必须从已信任的项目目录启动（家目录不行）：~/claude-phone。
umask 077
export PATH="$HOME/claude-ui/shim:$HOME/.local/bin:$PATH"
export LANG=zh_CN.UTF-8
cd "$HOME/claude-phone" || exit 1
exec "$HOME/.local/bin/claude" remote-control --name "Mac mini" --remote-control-session-name-prefix "mini" </dev/null
