#!/bin/zsh
# cui-watch check 用（12-29 卡顿修复后）：老板真用过小安（有“识别出句→开口”延迟记录）且已停用 10 分钟以上，
# 打印这次使用期间回声/插话统计，和 12-26 的 1153 次误打断对比。状态存 ~/.callcue/seen_vm_usage（上次统计到的时间戳）。
S=$HOME/.callcue/seen_vm_usage; last=$(cat $S 2>/dev/null); [[ -z $last ]] && last="12-29 23:59:59"
out=$(tsx sh mac 'Get-Content "$env:LOCALAPPDATA\callcue\callcue.log" -Tail 3000 | Select-String "voicemate"' 2>/dev/null | tr -d '\r' | grep '^[0-9][0-9]-[0-9][0-9] ')
[[ -z $out ]] && exit 0
new=$(print -r -- "$out" | awk -v l="$last" 'substr($0,1,14) > l')
print -r -- "$new" | grep -q '识别出句→开口' || exit 0
lastline=$(print -r -- "$new" | tail -1 | cut -c1-14)
now=$(TZ=Asia/Shanghai date '+%m-%d %H:%M:%S'); ago=$(TZ=Asia/Shanghai date -v-10M '+%m-%d %H:%M:%S')
[[ $lastline > $ago ]] && exit 0        # 还在用，等停用 10 分钟再统计
c() { print -r -- "$new" | grep -c -- "$1" }
print "小安有新的真实使用（$(print -r -- "$new" | head -1 | cut -c1-14) → $lastline），回声/插话统计："
print "  回复次数 $(c '识别出句→开口')；出声时短片段不算插话 $(c '短片段不算插话')；像回声不算插话 $(c '像回声不算插话')；整句非老板声纹当回声丢掉 $(c '当回声丢掉')；"
print "  真打断（一开口就停）$(c '一开口我就停')，其中出声中 $(print -r -- "$new" | grep '一开口我就停' | grep -c '出声中')；播放声卡断流行：$(print -r -- "$new" | grep '播放 本段' | grep -v '声卡断流 0 次' | wc -l | tr -d ' ')"
print "  对比 12-26：一天 1153 次“一开口就停”。请把这组数字 boss fyi 给组长（组长 12-29 要求）。"
print -r -- "$lastline" > $S
exit 0
