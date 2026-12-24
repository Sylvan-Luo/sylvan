#!/bin/zsh
# cui-watch check 用：笔记本 callcue.log 里有新的延迟记录（=真实用过一次）才打印，状态存 ~/.callcue/seen_usage
S=$HOME/.callcue/seen_usage; last=$(cat $S 2>/dev/null)
out=$(tsx sh mac 'Get-Content "$env:LOCALAPPDATA\callcue\callcue.log" -Tail 200 | Select-String "latency"' 2>/dev/null | tr -d '\r' | grep latency | grep -v voicemate)
[[ -z $out ]] && exit 0
new=$(print -r -- "$out" | awk -v l="$last" 'f{print} $0==l{f=1}')
[[ -z $last ]] && new=$(print -r -- "$out" | awk '$1 >= "12-09"')
cur=$(print -r -- "$out" | tail -1)
print -r -- "$cur" > $S
[[ -n $new ]] && { print "callcue 有新的真实使用记录："; print -r -- "$new" | tail -20; }
exit 0
