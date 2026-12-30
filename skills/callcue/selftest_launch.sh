#!/bin/zsh
# cui-watch check 用（12-30 起，每 12 小时）：经笔记本到 mini 的真实 ssh 线路（没有终端），用 brain.sh 的同一套拉起逻辑
# 拉一个假大脑，看能不能起来、ssh 断开后还在。正常不打印；失败才打印（叫醒维护的会话）。笔记本没连上时不打印。
tsx sh mac 'echo ok' 2>/dev/null | grep -q ok || exit 0
T=$(mktemp -d ~/.callcue/bstest-XXXX)
cat > $T/fake_brain.py <<PY
import os, socket, time
D = "$T"; s = socket.socket(socket.AF_UNIX); p = D + "/brain.sock"
s.bind(p); s.listen(1); open(D + "/brain.pid", "w").write(str(os.getpid())); time.sleep(30)
PY
sed -e "s#^D=\$HOME/.callcue; PY=\$HOME/.venvs/callcue/bin/python; SRC=\${0:A:h}/brain.py#D=$T; PY=$HOME/.venvs/callcue/bin/python; SRC=$T/fake_brain.py#" ~/tools/callcue/brain.sh > $T/b.sh
chmod +x $T/b.sh
grep -q "D=$T" $T/b.sh || { print "callcue 拉起自检：brain.sh 第一行格式变了，自检脚本要跟着改"; rm -rf $T; exit 0; }
out=$(tsx sh mac --timeout 60 "ssh -F D:\\ClaudeHub\\hs-motor\\config -o BatchMode=yes claude-motor-relay $T/b.sh ensure" 2>&1 | tr -d '\r' | tail -3)
sleep 2
if [[ -f $T/brain.pid ]] && kill -0 $(<$T/brain.pid) 2>/dev/null; then
  kill $(<$T/brain.pid)
  grep -q "retry via setsid" $T/brain.out 2>/dev/null && print "callcue 拉起自检：第一种方式失败、靠保险（setsid）才起来，brain.out：$(tail -3 $T/brain.out)"
else
  print "callcue 拉起自检失败：经 ssh 拉不起大脑（老板用小安/提词器会连不上）。ssh 输出：$out；brain.out：$(tail -3 $T/brain.out 2>/dev/null)"
fi
rm -rf $T; exit 0
