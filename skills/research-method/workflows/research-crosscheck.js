export const meta = {
  name: 'research-crosscheck',
  description: '研究方法·交叉验证：多个 agent 用不同方法独立求解 → 对比分歧 → 逐条裁决 → 红队反驳修正 → 报告',
  whenToUse: '有确定答案的难题（推导、计算、证明、统计结论、代码正确性），防止单个 agent 漏情况或算错。args: {question, context?, level?: quick|standard|thorough, n?}',
  phases: [
    { title: '独立求解', detail: 'N 个 agent 各用不同角度独立做，互相看不到' },
    { title: '对比', detail: '找共识与分歧点' },
    { title: '裁决分歧', detail: '每个分歧点一个裁判，必须亲自验算' },
    { title: '红队', detail: '不同视角的怀疑者尝试推翻当前答案，被推翻就修正' },
    { title: '报告' },
  ],
}

// ---------- 参数 ----------
const A = typeof args === 'string' ? { question: args } : (args || {})
if (!A.question) throw new Error('需要 args.question（完整、自包含的问题描述）')
const LEVEL = A.level || 'standard'
const N = A.n || (LEVEL === 'quick' ? 2 : LEVEL === 'thorough' ? 4 : 3)
const REDS = LEVEL === 'quick' ? 1 : LEVEL === 'thorough' ? 3 : 2
const MAX_FIX = LEVEL === 'thorough' ? 2 : 1
const MAX_CRUX = LEVEL === 'thorough' ? 6 : 4
const TASK = '【问题】\n' + A.question + (A.context ? '\n\n【背景材料 / 可读的文件】\n' + A.context : '')

const RULES = `
【工作规则】
- 数值、公式、概率、统计结论：能用代码验证的就真的写 Python 跑（python3 可用；临时文件放 /tmp/research-method/），不要只心算。
- 每一步写清依据；用到的假设单独列出，不许悄悄假设。
- 主动检查边界与特殊情况：0/空/极值/退化情形、符号、单位与量纲、定义域、题意的其他读法。
- 不确定就说不确定并给置信度；不编造文献、数据或结果。
- 只读用户文件，不修改。`

const ANGLES = [
  '从定义和第一性原理出发严格推导，每一步写依据。',
  '换一种独立的方法：数值模拟 / 写代码暴力枚举 / 小规模特例验证，用结果反推结论。',
  '先列出题意的所有可能读法、隐含假设和边界情形，逐一处理后再给结论。',
  '先回忆标准结论或文献中的同类结果，再自己独立推一遍并与之对照，指出差异。',
  '从反面入手：先尝试构造反例或找出最容易出错的步骤，再给出经得起这些检查的答案。',
]

// ---------- schemas ----------
const SOL = {
  type: 'object',
  properties: {
    answer: { type: 'string', description: '最终答案（简洁明确，可直接比较）' },
    approach: { type: 'string', description: '用的方法' },
    key_steps: { type: 'array', items: { type: 'string' } },
    assumptions: { type: 'array', items: { type: 'string' } },
    checks_done: { type: 'array', items: { type: 'string' }, description: '实际做过的验证（含代码运行结果）' },
    weak_points: { type: 'array', items: { type: 'string' }, description: '自己觉得最可能出错的地方' },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
  },
  required: ['answer', 'approach', 'key_steps', 'assumptions', 'checks_done', 'weak_points', 'confidence'],
}
const CMP = {
  type: 'object',
  properties: {
    consensus: { type: 'boolean', description: '所有解答的结论实质一致' },
    agreed: { type: 'array', items: { type: 'string' } },
    disagreements: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          crux: { type: 'string', description: '分歧的根源（具体到哪一步/哪个假设）' },
          positions: { type: 'string', description: '各方的说法和理由' },
        },
        required: ['crux', 'positions'],
      },
    },
    merged_answer: { type: 'string', description: '若一致，合并后的最佳答案；否则写目前倾向' },
  },
  required: ['consensus', 'agreed', 'disagreements', 'merged_answer'],
}
const VERDICT = {
  type: 'object',
  properties: {
    crux: { type: 'string' },
    ruling: { type: 'string', description: '哪一方对，或都不对时的正确说法' },
    evidence: { type: 'string', description: '亲自验算/推导的过程与结果' },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
  },
  required: ['crux', 'ruling', 'evidence', 'confidence'],
}
const DRAFT = {
  type: 'object',
  properties: {
    answer: { type: 'string' },
    derivation: { type: 'string', description: '完整的论证/推导主线' },
    assumptions: { type: 'array', items: { type: 'string' } },
    open_issues: { type: 'array', items: { type: 'string' } },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
    changes: { type: 'string', description: '相对上一版改了什么、为什么（首版写“首版”）' },
  },
  required: ['answer', 'derivation', 'assumptions', 'open_issues', 'confidence', 'changes'],
}
const RED = {
  type: 'object',
  properties: {
    refuted: { type: 'boolean', description: '找到了足以改变结论或使论证不成立的错误' },
    severity: { type: 'string', enum: ['fatal', 'major', 'minor', 'none'] },
    issues: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          issue: { type: 'string' },
          evidence: { type: 'string', description: '具体证据：重算结果、反例、出错的步骤' },
          fix: { type: 'string' },
        },
        required: ['issue', 'evidence', 'fix'],
      },
    },
  },
  required: ['refuted', 'severity', 'issues'],
}
const J = (x) => JSON.stringify(x, null, 1)

// ---------- 1. 独立求解 ----------
phase('独立求解')
log(`level=${LEVEL}：${N} 个独立求解者，${REDS} 个红队`)
const sols = (await parallel(Array.from({ length: N }, (_, i) => () =>
  agent(`${TASK}\n\n你是独立求解者 #${i + 1}。其他人在用别的方法做同一题，你看不到他们的结果。\n【你的角度】${ANGLES[i % ANGLES.length]}\n${RULES}\n\n给出你的完整解答。`,
    { label: `求解#${i + 1}`, phase: '独立求解', schema: SOL })))).filter(Boolean)
if (!sols.length) throw new Error('所有求解者都失败了')

// ---------- 2. 对比 ----------
phase('对比')
const cmp = await agent(`${TASK}\n\n下面是 ${sols.length} 份互相独立的解答。逐一对比：哪些结论实质一致（只是表述不同不算分歧），哪些有分歧。
对每个分歧，追到根源——是哪一步计算、哪个假设、对题意的哪种读法不同。不要自己裁决谁对，只把分歧讲清楚。
注意：所有人都一致的地方也可能一起错，若你看到共同的可疑步骤，也作为一个分歧列出。

${sols.map((s, i) => `=== 解答 #${i + 1} ===\n${J(s)}`).join('\n\n')}`,
  { label: '对比', phase: '对比', schema: CMP })
if (!cmp) throw new Error('对比 agent 失败（可能额度用完），用 resumeFromRunId 续跑')

// ---------- 3. 裁决分歧 ----------
let verdicts = []
if (cmp.disagreements.length) {
  phase('裁决分歧')
  const cruxes = cmp.disagreements.slice(0, MAX_CRUX)
  if (cmp.disagreements.length > MAX_CRUX) log(`分歧 ${cmp.disagreements.length} 个，只裁决前 ${MAX_CRUX} 个，其余写进报告的遗留问题`)
  verdicts = (await parallel(cruxes.map((d, i) => () =>
    agent(`${TASK}\n\n你是裁判。多位求解者在下面这一点上有分歧：\n【分歧】${d.crux}\n【各方说法】${d.positions}\n
不要按人数或语气判断，必须亲自重新推导或写代码验算，给出哪一方对（也可能都不对）。${RULES}`,
      { label: `裁决#${i + 1}`, phase: '裁决分歧', schema: VERDICT, effort: 'high' })))).filter(Boolean)
}

// ---------- 4. 形成草稿 + 红队 ----------
phase('红队')
let draft = await agent(`${TASK}\n\n根据下面的独立解答、对比结论和裁决结果，写出当前最可靠的完整答案。裁决的结论优先于多数意见。
【对比】\n${J(cmp)}\n【裁决】\n${J(verdicts)}\n【原始解答】\n${sols.map((s, i) => `#${i + 1}: ${J(s)}`).join('\n')}\n${RULES}`,
  { label: '汇总草稿', phase: '红队', schema: DRAFT })
if (!draft) throw new Error('汇总 agent 失败（可能额度用完），用 resumeFromRunId 续跑')

const LENSES = [
  '计算与推导：逐步重算所有关键数字、公式变形、求和/积分/概率，用代码复核。',
  '遗漏与假设：漏掉的情形、边界条件、隐含假设、题意的其他读法、能推翻结论的反例。',
  '整体合理性：数量级、极限情形下是否合理、与直觉和已知结论/文献是否矛盾。',
]
const history = []
for (let round = 0; round <= MAX_FIX; round++) {
  const reds = (await parallel(Array.from({ length: REDS }, (_, i) => () =>
    agent(`${TASK}\n\n下面是一份待审的答案。你是红队，任务是**推翻它**。\n【你的视角】${LENSES[i % LENSES.length]}\n
只报告有具体证据（重算结果、反例、指出的具体错误步骤）的问题；风格、措辞类意见不算。找不到实质错误就如实给 refuted=false、severity=none，不要硬凑。
【待审答案】\n${J(draft)}\n${RULES}`,
      { label: `红队#${i + 1}·第${round + 1}轮`, phase: '红队', schema: RED, effort: 'high' })))).filter(Boolean)
  const serious = reds.filter(r => r.refuted || r.severity === 'fatal' || r.severity === 'major')
  history.push({ round: round + 1, reds })
  log(`红队第 ${round + 1} 轮：${serious.length}/${reds.length} 认为有实质问题`)
  if (!serious.length || round === MAX_FIX) break
  const revised = await agent(`${TASK}\n\n红队对当前答案提出了下列问题。逐条核实：属实的就改，不属实的说明理由（必须有验算依据，不许因为对方语气强硬就让步，也不许为维护原答案而回避）。输出修订后的完整答案，并在 changes 里逐条写处理结果。
【当前答案】\n${J(draft)}\n【红队意见】\n${J(serious)}\n${RULES}`,
    { label: `修订·第${round + 1}轮`, phase: '红队', schema: DRAFT, effort: 'high' })
  if (!revised) { log('修订 agent 失败，保留上一版答案'); break }
  draft = revised
}

// ---------- 5. 报告 ----------
phase('报告')
const report = await agent(`把下面的多 agent 交叉验证过程整理成一份中文 Markdown 报告（直接输出 Markdown 正文）。结构：
## 结论（一两句话，带置信度）
## 推导/依据（精炼但完整，关键数字给出）
## 假设与适用范围
## 验证过程（几个独立解答是否一致、分歧点及裁决、红队发现及处理）
## 遗留问题 / 需要人工核实的地方（没有就写“无”）

【问题】${A.question}
【独立解答】${J(sols)}
【对比】${J(cmp)}
【裁决】${J(verdicts)}
【红队记录】${J(history)}
【最终答案】${J(draft)}`, { label: '报告', phase: '报告' })

return { report: report || '## 报告生成失败\n\n见 final 字段（最终答案）和 redteam 字段（红队记录）。', final: draft, solutions: sols, comparison: cmp, verdicts, redteam: history }
