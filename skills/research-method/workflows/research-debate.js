export const meta = {
  name: 'research-debate',
  description: '研究方法·辩论：两个 agent 独立立论 → 多轮互相质询、只在有证据时改立场 → 独立裁判亲自核实后裁决',
  whenToUse: '有争议、需要权衡的问题（方案 A vs B、某结论是否成立、某方法是否有偏、研究设计取舍）。args: {question, context?, positions?: [甲方立场, 乙方立场], rounds?: 1-4}',
  phases: [
    { title: '立论' },
    { title: '交锋', detail: '每轮双方读对方最新论点，指出具体错误、承认对方对的地方、修正自己的立场' },
    { title: '裁决', detail: '新的裁判读全部记录，亲自核实关键争议后裁决' },
  ],
}

const A = typeof args === 'string' ? { question: args } : (args || {})
if (!A.question) throw new Error('需要 args.question（完整、自包含的问题描述）')
const ROUNDS = Math.max(1, Math.min(4, A.rounds || 3))
const ASSIGNED = Array.isArray(A.positions) && A.positions.length === 2
const TASK = '【问题】\n' + A.question + (A.context ? '\n\n【背景材料 / 可读的文件】\n' + A.context : '')
const RULES = `
【规则】
- 论点要有可核查的依据：推导、代码运行结果、数据、可靠文献（不编造引用）。数值类主张尽量写 Python 实测（python3，临时文件放 /tmp/research-method/）。
- 反驳要具体：指出对方哪一句/哪一步错、为什么错、证据是什么。不做人身/语气上的攻击，不重复空话。
- 只有在对方给出具体、可验证的理由时才改变立场；改了必须写明是被哪条理由说服的。对方说得对的地方要明确承认。
- 不要为了“达成一致”而让步，也不要为了“赢”而回避对方的有效论据。目标是找出真相。
- 只读用户文件，不修改。`

const SIDES = ['甲', '乙']
const ANGLE = [
  '偏重严格推导和理论依据。',
  '偏重实证/数值检验和反例，先怀疑常见说法。',
]
const POS = {
  type: 'object',
  properties: {
    answer: { type: 'string', description: '我方当前结论（明确）' },
    argument: { type: 'string', description: '主要论证' },
    key_evidence: { type: 'array', items: { type: 'string' } },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
  },
  required: ['answer', 'argument', 'key_evidence', 'confidence'],
}
const TURN = {
  type: 'object',
  properties: {
    rebuttals: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          target: { type: 'string', description: '对方的哪个说法' },
          problem: { type: 'string' },
          evidence: { type: 'string' },
        },
        required: ['target', 'problem', 'evidence'],
      },
    },
    concessions: { type: 'array', items: { type: 'string' }, description: '承认对方正确的点' },
    position_changed: { type: 'boolean' },
    change_reason: { type: 'string', description: '若改变立场，被哪条理由说服；没变写“无”' },
    answer: { type: 'string' },
    argument: { type: 'string' },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
    agree_with_opponent: { type: 'boolean', description: '双方结论现在实质一致' },
  },
  required: ['rebuttals', 'concessions', 'position_changed', 'change_reason', 'answer', 'argument', 'confidence', 'agree_with_opponent'],
}
const JUDGE = {
  type: 'object',
  properties: {
    verdict: { type: 'string', description: '最终结论' },
    winner: { type: 'string', enum: ['甲', '乙', '都对一部分', '都不对'] },
    verified_claims: {
      type: 'array',
      items: {
        type: 'object',
        properties: { claim: { type: 'string' }, check: { type: 'string', description: '你亲自做的核实及结果' }, holds: { type: 'boolean' } },
        required: ['claim', 'check', 'holds'],
      },
    },
    unresolved: { type: 'array', items: { type: 'string' } },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
    report: { type: 'string', description: '给用户的中文 Markdown 报告：## 结论 / ## 理由 / ## 双方要点与交锋 / ## 已核实的关键主张 / ## 遗留分歧与需人工核实' },
  },
  required: ['verdict', 'winner', 'verified_claims', 'unresolved', 'confidence', 'report'],
}
const J = (x) => JSON.stringify(x, null, 1)

// ---------- 立论 ----------
phase('立论')
log(ASSIGNED ? `指定立场辩论：甲=${A.positions[0]}；乙=${A.positions[1]}` : '双方独立作答后辩论（未指定立场）')
const role = (i) => ASSIGNED
  ? `你是${SIDES[i]}方，你的立场是：「${A.positions[i]}」。请为它构建最强的论证，但必须诚实——若发现立场站不住，可以在后续交锋中修正。`
  : `你是${SIDES[i]}方。先独立作答（另一方也在独立作答，你看不到）。${ANGLE[i]}`
let cur = await parallel([0, 1].map(i => () =>
  agent(`${TASK}\n\n${role(i)}\n${RULES}\n\n给出你的立论。`, { label: `${SIDES[i]}·立论`, phase: '立论', schema: POS })))
if (!cur[0] || !cur[1]) throw new Error('立论阶段有一方失败')
const transcript = [{ round: 0, 甲: cur[0], 乙: cur[1] }]

// ---------- 交锋 ----------
phase('交锋')
for (let r = 1; r <= ROUNDS; r++) {
  const next = await parallel([0, 1].map(i => () =>
    agent(`${TASK}\n\n${role(i)}\n${RULES}\n
这是第 ${r}/${ROUNDS} 轮交锋。
【你上一轮的立场】\n${J(cur[i])}\n【对方（${SIDES[1 - i]}方）上一轮的立场】\n${J(cur[1 - i])}\n
请：1) 逐条反驳对方的具体错误（带证据）；2) 明确承认对方说对的地方；3) 给出你修正后（或维持）的结论与论证。`,
      { label: `${SIDES[i]}·第${r}轮`, phase: '交锋', schema: TURN })))
  if (!next[0] || !next[1]) { log(`第 ${r} 轮有一方失败，提前结束交锋`); break }
  cur = next
  transcript.push({ round: r, 甲: next[0], 乙: next[1] })
  if (next[0].agree_with_opponent && next[1].agree_with_opponent) { log(`第 ${r} 轮双方结论一致，结束交锋（裁判仍会独立核实）`); break }
}

// ---------- 裁决 ----------
phase('裁决')
const judge = await agent(`${TASK}\n\n你是独立裁判，没有参与辩论。下面是完整辩论记录。
- 不按谁说得多、谁更自信、谁最后让步来判；找出决定胜负的 2~5 个关键主张，**亲自**推导或写代码核实（python3 可用）。
- 双方一致的结论也要抽查——一致不等于正确。
- 如果双方都漏了重要情况，直接指出并给出你的结论。
- 报告里写清遗留分歧和需要人工核实的地方。

【辩论记录】\n${J(transcript)}`, { label: '裁判', phase: '裁决', schema: JUDGE, effort: 'high' })

if (!judge) {
  log('裁判没有返回结果（可能额度用完）。可以用 resumeFromRunId 续跑，只会重跑裁判这一步')
  return { report: '## 裁判未完成\n\n裁判 agent 失败（常见原因：额度用完）。辩论记录完整保留在 transcript 字段；用 Workflow 的 resumeFromRunId 续跑即可只补裁判这一步。', judge: null, transcript }
}
return { report: judge.report, judge, transcript }
