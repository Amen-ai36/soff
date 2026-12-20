const works = [
  {
    id: 'work-01',
    title: '面向知识增强的大语言模型检索方法研究',
    type: '论文',
    year: 2026,
    institution: '示例大学',
    field: '信息检索',
    authors: ['scholar-01', 'scholar-02'],
    source: '课程模拟数据集',
    updatedAt: '2026-11-17',
    abstract: '使用知识增强方法改善公开学术成果检索中的相关性判断。',
    public: true,
  },
  {
    id: 'work-02',
    title: '学术数据机构归一化规则与质量评估',
    type: '项目',
    year: 2025,
    institution: '示例研究院',
    field: '数据治理',
    authors: ['scholar-02', 'scholar-03'],
    source: '课程模拟数据集',
    updatedAt: '2026-10-20',
    abstract: '讨论机构别名、历史名称和公开来源质量之间的映射规则。',
    public: true,
  },
  {
    id: 'work-03',
    title: '面向科研门户的作者消歧实践',
    type: '论文',
    year: 2024,
    institution: '示例大学',
    field: '数据治理',
    authors: ['scholar-01', 'scholar-04'],
    source: '课程模拟数据集',
    updatedAt: '2026-09-08',
    abstract: '以规范学者 ID 和可解释证据辅助同名作者区分。',
    public: true,
  },
  {
    id: 'work-04',
    title: '公开成果版本与检索快照一致性',
    type: '专利',
    year: 2026,
    institution: '示例研究院',
    field: '信息检索',
    authors: ['scholar-03'],
    source: '课程模拟数据集',
    updatedAt: '2026-11-12',
    abstract: '通过版本标识避免分页、统计和详情混用不同公开快照。',
    public: true,
  },
  {
    id: 'work-05',
    title: '面向学术成果的领域变化可解释分析',
    type: '获奖',
    year: 2023,
    institution: '示例学院',
    field: '知识图谱',
    authors: ['scholar-04'],
    source: '课程模拟数据集',
    updatedAt: '2026-08-21',
    abstract: null,
    public: true,
  },
  {
    id: 'work-06',
    title: '公共成果质量门禁的模拟数据实验',
    type: '项目',
    year: null,
    institution: null,
    field: '数据治理',
    authors: ['scholar-02'],
    source: '课程模拟数据集',
    updatedAt: '2026-07-16',
    abstract: '用于演示未知年份和未知机构的显示规则。',
    public: true,
  },
]

const scholars = [
  {
    id: 'scholar-01',
    name: '李明',
    institution: '示例大学',
    field: '信息检索',
    bio: '研究方向为信息检索、知识增强和学术数据发现。',
    claimed: false,
  },
  {
    id: 'scholar-02',
    name: '李明',
    institution: '示例研究院',
    field: '数据治理',
    bio: '研究方向为机构归一、数据质量和公开成果治理。',
    claimed: true,
  },
  {
    id: 'scholar-03',
    name: '王宁',
    institution: '示例研究院',
    field: '信息检索',
    bio: '研究方向为版本一致性、检索系统和数据发布。',
    claimed: false,
  },
  {
    id: 'scholar-04',
    name: '陈岚',
    institution: '示例学院',
    field: '知识图谱',
    bio: '研究方向为知识图谱和领域变化分析。',
    claimed: false,
  },
]

const claims = [
  {
    id: 'claim-demo-01',
    scholarId: 'scholar-02',
    applicant: '模拟用户',
    relation: '本人申请维护公开门户',
    status: 'PENDING',
    submittedAt: '2026-11-17 10:20',
    reason: '待管理员核验公开身份材料。',
    simulated: true,
  },
]

const tasks = [
  { id: 'task-01', source: 'OpenAlex 公开数据', status: 'RUNNING', processed: 8420, version: 28 },
  { id: 'task-02', source: 'DBLP 公开数据', status: 'RETRY_WAIT', processed: 3120, version: 27 },
  { id: 'task-03', source: '课程模拟数据', status: 'STOPPED', processed: 10240, version: 27 },
]

const clone = (value) => JSON.parse(JSON.stringify(value))

function delay(value) {
  return Promise.resolve(clone(value))
}

function failIfRequested(fault) {
  if (fault === 'DEPENDENCY_UNAVAILABLE') {
    const error = new Error('公开检索依赖暂时不可用')
    error.code = 'DEPENDENCY_UNAVAILABLE'
    throw error
  }
}

export function createMockProvider() {
  return {
    async searchWorks(query, fault) {
      failIfRequested(fault)
      const needle = String(query.keyword ?? '').trim().toLocaleLowerCase()
      const rows = works.filter((work) => {
        const text = `${work.title} ${work.abstract ?? ''} ${work.field}`.toLocaleLowerCase()
        const matchesKeyword = needle.length === 0 || text.includes(needle)
        const matchesType = query.type === '全部' || work.type === query.type
        const matchesYear = query.year === '全部' || String(work.year ?? '') === String(query.year)
        return work.public && matchesKeyword && matchesType && matchesYear
      })
      const start = (query.page - 1) * query.pageSize
      return delay({
        rows: rows.slice(start, start + query.pageSize),
        total: rows.length,
        page: query.page,
        pageSize: query.pageSize,
        version: 'PUBLIC-SIM-28',
        updatedAt: '2026-11-17 12:00',
      })
    },
    async searchScholars(keyword) {
      const needle = String(keyword ?? '').trim().toLocaleLowerCase()
      return delay(scholars.filter((scholar) => `${scholar.name} ${scholar.institution} ${scholar.field}`.toLocaleLowerCase().includes(needle)))
    },
    async getWork(id) {
      return delay(works.find((work) => work.id === id) ?? null)
    },
    async getScholar(id) {
      return delay(scholars.find((scholar) => scholar.id === id) ?? null)
    },
    async listScholarWorks(id) {
      return delay(works.filter((work) => work.public && work.authors.includes(id)))
    },
    async getStats() {
      return delay({
        version: 'PUBLIC-SIM-28',
        updatedAt: '2026-11-17 12:00',
        total: 10240,
        unknownFieldCount: 655,
        types: [
          { label: '论文', count: 5120, share: 50 },
          { label: '项目', count: 2560, share: 25 },
          { label: '专利', count: 1536, share: 15 },
          { label: '获奖', count: 1024, share: 10 },
        ],
        institutions: [
          { label: '示例大学', count: 4200 },
          { label: '示例研究院', count: 3150 },
          { label: '示例学院', count: 2235 },
          { label: '未知', count: 655 },
        ],
        years: [
          { label: '2024', count: 2800 },
          { label: '2025', count: 3350 },
          { label: '2026', count: 4090 },
        ],
      })
    },
    async listClaims() {
      return delay(claims)
    },
    async createClaim(input) {
      const existing = claims.find((claim) => claim.scholarId === input.scholarId && claim.status === 'PENDING')
      if (existing) {
        const error = new Error('已有待审核申请')
        error.code = 'DUPLICATE_CLAIM'
        error.claim = clone(existing)
        throw error
      }
      const claim = {
        id: `claim-sim-${claims.length + 1}`,
        scholarId: input.scholarId,
        applicant: '模拟用户',
        relation: input.relation,
        status: 'PENDING',
        submittedAt: '2026-12-01 10:00',
        reason: '申请已进入模拟审核队列。',
        simulated: true,
      }
      claims.push(claim)
      return delay(claim)
    },
    async updateProfile(id, profile) {
      return delay({ id, ...profile, version: 13, sync: 'SYNC_PENDING' })
    },
    async submitFeedback(input) {
      return delay({ id: `feedback-sim-${Date.now()}`, type: input.type, status: 'RECEIVED', simulated: true })
    },
    async listReviewClaims() {
      return delay(claims)
    },
    async decideClaim(id, decision) {
      const claim = claims.find((item) => item.id === id)
      if (!claim) throw new Error('申请不可访问')
      if (!['APPROVED', 'REJECTED'].includes(decision.decision)) throw new Error('审核决定无效')
      if (claim.status !== 'PENDING') {
        const error = new Error('申请已被处理，请刷新权威状态')
        error.code = 'VERSION_CONFLICT'
        throw error
      }
      claim.status = decision.decision
      if (claim.status === 'APPROVED') {
        const target = scholars.find(p => p.id === claim.scholarId)
        if (target) target.claimed = true
      }
      claim.reason = decision.reason
      return delay(claim)
    },
    async listTasks() {
      return delay(tasks)
    },
    async createTask(source) {
      const task = { id: `task-${tasks.length + 1}`, source, status: 'PENDING', processed: 0, version: 28 }
      tasks.push(task)
      return delay(task)
    },
    async updateTask(id, action) {
      const task = tasks.find((item) => item.id === id)
      if (!task) throw new Error('任务不可访问')
      task.status = action === 'retry' ? 'RUNNING' : 'STOPPED'
      return delay(task)
    },
    async getCollaborations() {
      return delay({
        nodes: scholars.filter((scholar) => scholar.id === 'scholar-01' || scholar.id === 'scholar-02' || scholar.id === 'scholar-03'),
        edges: [{ a: 'scholar-01', b: 'scholar-02', weight: 1, workIds: ['work-01'] }],
        version: 'PUBLIC-SIM-28',
      })
    },
  }
}

export { claims, scholars, works }
