import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { toDoctorView } from '../../domain/triage/projections'
import { makeSyntheticCase } from '../../test/fixtures/scenarios'
import { DoctorMedicalRecord } from './DoctorMedicalRecord'

describe('DoctorMedicalRecord', () => {
  it('renders the approved first-version section order and limited identity fields', () => {
    const caseData = toDoctorView(makeSyntheticCase('routine-digestive'))
    caseData.patientName = '测试患儿'
    caseData.presentIllness = '右下腹疼痛十二小时。'
    caseData.clarificationHistory = [{
      round: 1,
      promptAnswers: [{ promptId: 'pain', promptText: '疼痛在哪里？', answerText: null }],
    }]
    render(<DoctorMedicalRecord caseData={caseData} doctorArea={<h2>医生诊疗区</h2>} />)

    const record = screen.getByLabelText('电子病历')
    const content = record.textContent ?? ''
    for (const heading of ['主诉', '现病史', '问诊记录', '系统拟诊', '建议诊疗项目']) {
      expect(content).toContain(heading)
    }
    expect(content.indexOf('主诉')).toBeLessThan(content.indexOf('现病史'))
    expect(content.indexOf('现病史')).toBeLessThan(content.indexOf('问诊记录'))
    expect(content.indexOf('问诊记录')).toBeLessThan(content.indexOf('系统拟诊'))
    expect(content.indexOf('系统拟诊')).toBeLessThan(content.indexOf('建议诊疗项目'))
    expect(content.indexOf('建议诊疗项目')).toBeLessThan(content.indexOf('医生诊疗区'))
    expect(screen.getByText('未回答')).toBeInTheDocument()
    expect(content).not.toContain('过敏史')
    expect(content).not.toContain('病历陈述者')
    expect(content).not.toContain('可靠程度')
  })
})
