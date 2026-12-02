export const meta = {
  name: 'research-decompose',
  description: '研究方法·分解协作：规划者拆成子问题（可分阶段）→ 每个子问题求解+独立复核+修正 → 整合 → 完整性/一致性审查 → 报告',
  whenToUse: '大问题、一个 agent 装不下或容易顾此失彼的任务（文献综述、方案设计、多部分推导、实证研究设计、复杂分析）。args: {question, context?, max_subtasks?: 默认 5, level?: standard|thorough}',
  phases: [
    { title: '规划' },
    { title: '子问题', detail: '每个子问题：求解 → 独立复核 → 必要时修正' },
    { title: '整合' },
    { title: '审查', detail: '完整性 + 一致性 + 红队，必要时补做并修订' },
  ],
}

const A = typeof args === 'string' ? { question: args } : (args || {})
if (!A.question) throw new Error('需要 args.question（完整、自包含的问题描述）')
const MAXN = Math.max(2, Math.min(10, A.max_subtasks || 5))
const THOROUGH = A.level === 'thorough'
const TASK = '【总问题】\n' + A.question + (A.context ? '\n\n【背景材料 / 可读的文件】\n' + A.context : '')
const RULES = `
【工作规则】
- 数值、公式、统计结论能用代码验证就真的写 Python 跑（python3，临时文件放 /tmp/research-method/）。
- 每一步写依据；假设单独列出；主动检查边界与特殊情况。
- 不编造文献、数据或结果；不确定就说并给置信度。只读用户文件，不修改。`

const PLAN = {
  type: 'object',
  properties: {
    restated_goal: { type: 'string', description: '把总问题重述成可检验的目标' },
    shared_definitions: { type: 'string', description: '所有子任务共用的记号、定义、口径、数据范围（保证各部分能拼起来）' },
    stages: {
      type: 'array',
      description: '按依赖分阶段；同一阶段内的子任务互相独立可并行；后一阶段能看到前面阶段的结果',
      items: {
        type: 'array',
        items: {
          type: 'object',
          properties: {
            id: { type: 'string' },
            title: { type: 'string' },
            task: { type: 'string', description: '自包含的子任务说明' },
            deliverable: { type: 'string', description: '要交付什么、怎样算做对' },
          },
          required: ['id', 'title', 'task', 'deliverable'],
        },
      },
    },
    integration_plan: { type: 'string' },
    risks: { type: 'array', items: { type: 'string' }, description: '最容易出错或遗漏的地方' },
  },
  required: ['restated_goal', 'shared_definitions', 'stages', 'integration_plan', 'risks'],
}
const RES = {
  type: 'object',
  properties: {
    result: { type: 'string', description: '子任务的完整成果' },
    checks_done: { type: 'array', items: { type: 'string' } },
    assumptions: { type: 'array', items: { type: 'string' } },
    caveats: { type: 'array', items: { type: 'string' } },
    confidence: { type: 'number', minimum: 0, maximum: 1 },
  },
  required: ['result', 'checks_done', 'assumptions', 'caveats', 'confidence'],
}
const REVIEW = {
  type: 'object',
  properties: {
    ok: { type: 'boolean', description: '没有实质错误或遗漏' },
    issues: {
      type: 'array',
      items: {
        type: 'object',
        properties: { issue: { type: 'string' }, evidence: { type: 'string' }, severity: { type: 'string', enum: ['fatal', 'major', 'minor'] } },
        required: ['issue', 'evidence', 'severity'],
      },
    },
  },
  required: ['ok', 'issues'],
}
const CRIT = {
  type: 'object',
  properties: {
    errors: { type: 'array', items: { type: 'string' }, description: '有证据的错误或前后矛盾' },
    gaps: { type: 'array', items: { type: 'string' }, description: '没覆盖到但影响结论的部分' },
    needs_revision: { type: 'boolean' },
  },
  required: ['errors', 'gaps', 'needs_revision'],
}
const J = (x) => JSON.stringify(x, null, 1)
const serious = (rv) => rv && (!rv.ok) && rv.issues.some(x => x.severity !== 'minor')

// ---------- 规划 ----------
phase('规划')
const plan = await agent(`${TASK}\n\n你是规划者。把总问题拆成至多 ${MAXN} 个子任务，要求：
- 每个子任务自包含、可单独验证，交付物明确；
- 有依赖的放到后面的阶段（stages 是阶段数组，每阶段内并行）；
- 写出共用定义/口径，保证结果能拼起来；
- 列出最容易出错或遗漏的地方（risks），整合与审查时会逐条核对。
不要自己解题。`, { label: '规划', phase: '规划', schema: PLAN, effort: 'high' })
if (!plan) throw new Error('规划 agent 失败（可能额度用完），用 resumeFromRunId 续跑')

let total = 0
const stages = plan.stages.map(st => st.filter(() => (total++ < MAXN))).filter(st => st.length)
if (total > MAXN) log(`规划给了 ${total} 个子任务，只做前 ${MAXN} 个`)
log(`共 ${stages.length} 个阶段，${stages.flat().length} 个子任务`)

// ---------- 子问题 ----------
phase('子问题')
const done = []
for (let s = 0; s < stages.length; s++) {
  const prior = done.length ? '\n【前面阶段已完成的结果】\n' + done.map(d => `[${d.id} ${d.title}]\n${d.final.result}`).join('\n\n') : ''
  const out = await pipeline(stages[s],
    (t) => agent(`${TASK}\n\n【共用定义】${plan.shared_definitions}${prior}\n
你负责子任务 ${t.id}「${t.title}」：\n${t.task}\n【交付】${t.deliverable}\n${RULES}`,
      { label: `${t.id}·求解`, phase: '子问题', schema: RES }),
    (res, t) => agent(`${TASK}\n\n【共用定义】${plan.shared_definitions}\n
独立复核子任务 ${t.id}「${t.title}」的成果，目标是找出错误：重算关键数字、检查遗漏情形和假设、看是否满足交付要求。
只报告有证据的实质问题；找不到就 ok=true。\n【子任务】${t.task}\n【交付要求】${t.deliverable}\n【成果】\n${J(res)}\n${RULES}`,
      { label: `${t.id}·复核`, phase: '子问题', schema: REVIEW, effort: 'high' })
      .then(rv => ({ res, rv })),
    async ({ res, rv }, t) => {
      if (!res) throw new Error(t.id + ' 求解失败')
      let final = res
      if (serious(rv)) {
        final = (await agent(`${TASK}\n\n【共用定义】${plan.shared_definitions}\n
子任务 ${t.id}「${t.title}」的成果被复核指出问题。逐条核实：属实就改，不属实说明理由（要有验算依据）。输出修订后的完整成果，在 caveats 里写明处理结果。
【子任务】${t.task}\n【原成果】${J(res)}\n【复核意见】${J(rv)}\n${RULES}`,
          { label: `${t.id}·修正`, phase: '子问题', schema: RES, effort: 'high' })) || res
      }
      return { id: t.id, title: t.title, final, review: rv, revised: final !== res }
    })
  stages[s].forEach((t, i) => { if (!out[i]) log(`子任务 ${t.id} 失败，整合时缺这一块`) })
  done.push(...out.filter(Boolean))
}

// ---------- 整合 ----------
phase('整合')
const integrate = (extra) => agent(`${TASK}\n\n把各子任务成果整合成对总问题的完整回答（中文 Markdown 正文）。
- 按整合方案组织；检查各部分口径、记号、数字是否前后一致，矛盾处要处理并说明；
- 逐条对照风险清单，说明各风险是否已处理；
- 明确写出结论、依据、假设与适用范围、遗留问题。
【重述的目标】${plan.restated_goal}\n【共用定义】${plan.shared_definitions}\n【整合方案】${plan.integration_plan}\n【风险清单】${J(plan.risks)}
【子任务成果】\n${done.map(d => `### ${d.id} ${d.title}\n${J(d.final)}`).join('\n\n')}${extra || ''}`,
  { label: extra ? '整合·修订' : '整合', phase: '整合', effort: 'high' })
let answer = await integrate()
if (!answer) throw new Error('整合 agent 失败（可能额度用完），用 resumeFromRunId 续跑')

// ---------- 审查 ----------
phase('审查')
const critics = THOROUGH
  ? ['完整性：总问题的哪些方面没覆盖、风险清单哪些没处理', '正确性：关键数字和推导重算，前后矛盾', '红队：尝试推翻核心结论']
  : ['完整性与一致性：没覆盖的方面、未处理的风险、前后矛盾', '正确性与红队：重算关键数字，尝试推翻核心结论']
const crit = (await parallel(critics.map((lens, i) => () =>
  agent(`${TASK}\n\n审查下面这份整合后的回答。【你的视角】${lens}\n只报告有证据、会影响结论的问题。\n【风险清单】${J(plan.risks)}\n【回答】\n${answer}\n${RULES}`,
    { label: `审查#${i + 1}`, phase: '审查', schema: CRIT, effort: 'high' })))).filter(Boolean)
const need = crit.filter(c => c.needs_revision && (c.errors.length || c.gaps.length))
if (need.length) {
  log(`审查发现 ${need.length} 份需修订的意见，修订一次`)
  answer = (await integrate(`\n\n【上一版回答】\n${answer}\n【审查意见——逐条核实，属实就改（缺口就补做分析），不属实说明理由】\n${J(need)}`)) || answer
}

return { report: answer, plan, subtasks: done, critiques: crit, revised_after_review: need.length > 0 }
