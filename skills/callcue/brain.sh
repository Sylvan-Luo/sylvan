#!/bin/zsh
# 笔记本端经 ssh 调用：确保大脑在跑（没在跑就后台拉起），然后一直挂着直到连接断开。
#   brain.sh          确保 + 挂着（给 ssh -L 用）
#   brain.sh ensure   只确保在跑
#   brain.sh stop     停掉
D=$HOME/.callcue; PY=$HOME/.venvs/callcue/bin/python; SRC=${0:A:h}/brain.py
mkdir -p $D; chmod 700 $D
alive() { [[ -f $D/brain.pid ]] && kill -0 $(<$D/brain.pid) 2>/dev/null && [[ -S $D/brain.sock ]] }
case $1 in
  stop) alive && kill $(<$D/brain.pid); exit 0;;
esac
if ! alive; then
  nohup $PY $SRC >> $D/brain.out 2>&1 < /dev/null &!
  for i in {1..50}; do alive && break; sleep 0.2; done
fi
alive && print "callcue brain ready" || { print "callcue brain FAILED"; tail -5 $D/brain.out; exit 1; }
[[ $1 == ensure ]] && exit 0
cat > /dev/null
