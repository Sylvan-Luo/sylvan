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
  # 12-30：经 ssh（没有终端）拉起时 macOS 的 nohup 报“can't detach from console”直接失败，大脑起不来。
  # 改成子 shell 里忽略 HUP 再 exec，并 disown（&!），不依赖 nohup。
  ( trap '' HUP; exec $PY $SRC ) >> $D/brain.out 2>&1 < /dev/null &!
  p1=$!
  for i in {1..50}; do alive && break; kill -0 $p1 2>/dev/null || break; sleep 0.2; done
  if ! alive && ! kill -0 $p1 2>/dev/null; then    # 保险：第一种方式的进程已经没了，再用 Python 新开会话（setsid）拉一次
    print "first launch failed, retry via setsid" >> $D/brain.out
    $PY -c 'import subprocess,sys; subprocess.Popen([sys.executable, sys.argv[1]], start_new_session=True, stdin=subprocess.DEVNULL, stdout=open(sys.argv[2],"ab"), stderr=subprocess.STDOUT)' $SRC $D/brain.out
  fi
  for i in {1..75}; do alive && break; sleep 0.2; done
fi
alive && print "callcue brain ready" || { print "callcue brain FAILED"; tail -5 $D/brain.out; exit 1; }
[[ $1 == ensure ]] && exit 0
cat > /dev/null
