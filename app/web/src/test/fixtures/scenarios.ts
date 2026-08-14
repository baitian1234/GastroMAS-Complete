import type { TriageCase, Urgency } from '../../domain/triage/types'

export type ScenarioId =
  | 'routine-digestive'
  | 'bleeding-risk'
  | 'missing-information'
  | 'resume-draft'
  | 'analysis-retry'
  | 'missing-evidence'
  | 'emergency-red-flag'

export const scenarioCatalog: Array<{ id: ScenarioId; title: string; description: string }> = [
  { id: 'routine-digestive', title: '普通消化不适', description: '完整走通普通导诊' },
  { id: 'bleeding-risk', title: '出血风险', description: '在医生队列中标记为优先' },
  { id: 'missing-information', title: '信息缺失', description: '将 Critic 缺口转为优先补问' },
  { id: 'resume-draft', title: '中途恢复', description: '验证刷新后恢复回答和草稿' },
  { id: 'analysis-retry', title: '分析重试', description: '第一次失败，第二次成功' },
  { id: 'missing-evidence', title: '依据缺失', description: '显示真实依据空状态' },
  { id: 'emergency-red-flag', title: '危险信号', description: '提前结束导诊并给出紧急行动建议' },
]

interface ScenarioContent {
  displayName: string
  age: number
  sex: '男' | '女'
  urgency: Urgency
  chiefComplaint: string
  department: string
  action: string
  safetyNotice: string
  story: string[]
  candidateDirections: string[]
  criticGaps: string[]
}

const content: Record<ScenarioId, ScenarioContent> = {
  'routine-digestive': {
    displayName: '赵先生',
    age: 41,
    sex: '男',
    urgency: 'routine',
    chiefComplaint: '反复上腹胀满',
    department: '消化内科',
    action: '建议预约消化内科就诊',
    safetyNotice: '如出现持续加重的腹痛、呕血或黑便，请及时就医。',
    story: ['近一个月反复出现上腹胀满，多在进食后明显。', '暂无呕血、黑便或持续发热。'],
    candidateDirections: ['功能性消化不良可能'],
    criticGaps: ['是否伴有早饱、嗳气或明显体重下降？'],
  },
  'bleeding-risk': {
    displayName: '周先生',
    age: 55,
    sex: '男',
    urgency: 'priority',
    chiefComplaint: '黑便 2 天，伴头晕乏力',
    department: '消化内科',
    action: '建议尽快前往医院就诊',
    safetyNotice: '如出现晕厥、心悸、大汗或生命体征不稳，请立即急诊处理。',
    story: ['近 2 天反复解黑便，约 3 次/日，伴头晕、乏力。', '暂无呕血和明显腹痛，长期服用阿司匹林。'],
    candidateDirections: ['上消化道出血可能', '需同时评估失血性贫血风险'],
    criticGaps: ['当前血压、心率，是否出现晕厥或心悸？', '黑便每日大约几次，量是否持续增加？'],
  },
  'missing-information': {
    displayName: '林女士',
    age: 32,
    sex: '女',
    urgency: 'priority',
    chiefComplaint: '右下腹痛，伴低热',
    department: '普通外科',
    action: '建议尽快完成线下评估',
    safetyNotice: '如腹痛持续加重、反复呕吐或高热，请及时急诊。',
    story: ['患者描述右下腹痛并伴低热，具体开始时间和变化过程不清。'],
    candidateDirections: ['需线下排查急性腹部疾病'],
    criticGaps: ['腹痛从什么位置开始，是否逐渐转移到右下腹？', '是否伴恶心、呕吐或食欲明显下降？'],
  },
  'resume-draft': {
    displayName: '许女士',
    age: 46,
    sex: '女',
    urgency: 'routine',
    chiefComplaint: '反酸、胸骨后烧灼感',
    department: '消化内科',
    action: '建议预约消化内科就诊',
    safetyNotice: '如同时出现持续胸痛、出汗或呼吸困难，请立即就医。',
    story: ['近两周反复反酸，伴胸骨后烧灼感，夜间较明显。'],
    candidateDirections: ['胃食管反流相关症状可能'],
    criticGaps: ['症状是否与进食、平卧或体力活动相关？'],
  },
  'analysis-retry': {
    displayName: '张先生',
    age: 29,
    sex: '男',
    urgency: 'routine',
    chiefComplaint: '腹泻 3 天',
    department: '消化内科',
    action: '建议根据症状变化安排就诊',
    safetyNotice: '如出现明显脱水、高热或便血，请及时就医。',
    story: ['近 3 天腹泻，暂无便血和持续高热。'],
    candidateDirections: ['急性胃肠道感染或饮食相关不适可能'],
    criticGaps: ['每日大便次数以及是否能正常进水？'],
  },
  'missing-evidence': {
    displayName: '陈女士',
    age: 38,
    sex: '女',
    urgency: 'routine',
    chiefComplaint: '间歇性腹部不适',
    department: '消化内科',
    action: '建议先补充信息后安排就诊',
    safetyNotice: '如症状持续加重，请及时线下就诊。',
    story: ['当前只有简短主诉，暂无可核对的知识依据。'],
    candidateDirections: ['需在补充信息后再评估'],
    criticGaps: ['请补充疼痛部位、持续时间和诱因。'],
  },
  'emergency-red-flag': {
    displayName: '患者',
    age: 58,
    sex: '男',
    urgency: 'emergency',
    chiefComplaint: '呕血并伴晕厥感',
    department: '急诊科',
    action: '请尽快寻求紧急医疗帮助',
    safetyNotice: '请立即联系急救或前往最近急诊，不要自行驾车。',
    story: ['患者回答中出现呕血和晕厥感，导诊已提前结束。'],
    candidateDirections: ['需紧急排查消化道出血'],
    criticGaps: ['由急诊医生优先确认当前生命体征。'],
  },
}

export function makeSyntheticCase(id: ScenarioId): TriageCase {
  const item = content[id]
  const isEvidenceMissing = id === 'missing-evidence'
  const initialStatus = id === 'resume-draft' || id === 'analysis-retry' ? 'draft' : 'waiting'

  return {
    id: `case-${id}`,
    scenarioId: id,
    displayName: item.displayName,
    age: item.age,
    sex: item.sex,
    createdAt: '2026-07-10T09:36:00+08:00',
    status: initialStatus,
    urgency: item.urgency,
    chiefComplaint: item.chiefComplaint,
    answers: [],
    patientResult: {
      department: item.department,
      action: item.action,
      preparation: ['携带已有检查结果', '记录目前正在服用的药物'],
      safetyNotice: item.safetyNotice,
    },
    clinicalAnalysis: {
      patientStory: item.story,
      evidence: isEvidenceMissing
        ? []
        : [
            { id: `${id}-e1`, label: item.chiefComplaint, kind: 'positive', source: 'patient' },
            { id: `${id}-e2`, label: item.safetyNotice, kind: 'risk', source: 'triage' },
          ],
      mechanisms: isEvidenceMissing
        ? []
        : [{ id: `${id}-m1`, label: '待医生结合病史核对的机制', explanation: '当前仅作为导诊辅助。' }],
      decisions: isEvidenceMissing
        ? []
        : [{ id: `${id}-d1`, label: item.action, detail: '需由医生根据线下评估确认。' }],
      candidateDirections: item.candidateDirections,
      criticGaps: item.criticGaps,
      sourceCount: isEvidenceMissing ? { answers: 1, history: 0, knowledge: 0 } : { answers: 12, history: 3, knowledge: 8 },
    },
    consultation: {
      transcript: ['医生：请补充描述目前最主要的不适。'],
      doctorNotes: '',
      assessment: '',
      plan: '',
      revisions: [],
    },
  }
}
