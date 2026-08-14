import type { AnswerValue } from '../../domain/triage/types'

export type QuestionType = 'text' | 'single' | 'multi' | 'duration'

export interface TriageQuestion {
  id: string
  title: string
  label: string
  type: QuestionType
  required: boolean
  options?: string[]
  placeholder?: string
}

export const triageQuestions: TriageQuestion[] = [
  {
    id: 'chief-complaint',
    title: '请用一句话说明最主要的不适',
    label: '主要不适',
    type: 'text',
    required: true,
    placeholder: '例如：近两天反复黑便，还有些头晕',
  },
  {
    id: 'duration',
    title: '症状持续了多久？',
    label: '持续时间',
    type: 'duration',
    required: true,
    options: ['今天刚出现', '1–3 天', '4–7 天', '1 周以上', '1 个月以上'],
  },
  {
    id: 'red-flags',
    title: '现在是否出现以下任一情况？',
    label: '需要特别注意的情况',
    type: 'multi',
    required: true,
    options: ['呕血或大量便血', '晕厥或无法站立', '胸痛或明显呼吸困难', '持续高热', '以上均无'],
  },
  {
    id: 'medication',
    title: '目前是否长期服用药物？',
    label: '用药情况',
    type: 'single',
    required: true,
    options: ['是，正在长期用药', '否', '不确定'],
  },
  {
    id: 'additional-description',
    title: '还有什么想让医生提前知道的？',
    label: '补充说明',
    type: 'text',
    required: false,
    placeholder: '可以填写既往病史、用药名称或最担心的事',
  },
]

export type AnswerMap = Record<string, AnswerValue>
