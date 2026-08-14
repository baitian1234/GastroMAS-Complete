const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const ROOT = path.join(__dirname, '..', 'miniprogram')
const read = (relative) => fs.readFileSync(path.join(ROOT, relative), 'utf8')

test('production page registry and home contain no synthetic scenario entry', () => {
  const app = JSON.parse(read('app.json'))
  assert.equal(app.pages.includes('pages/scenarios/index'), false)
  assert.doesNotMatch(read('pages/home/index.js'), /openScenarios|ensureDoctorQueue/)
  assert.doesNotMatch(read('pages/home/index.wxml'), /场景示例/)
  assert.match(read('pages/home/index.js'), /account-login/)
  assert.match(read('pages/account-login/index.js'), /loginDoctorAccount/)
  const intake = JSON.parse(read('pages/doctor-intake/index.json'))
  assert.equal(intake.usingComponents['ui-notice'], '../../components/notice/index')
  assert.equal(intake.usingComponents['ui-bottom-sheet'], '../../components/bottom-sheet/index')
})

test('patient questionnaire is server-driven and submits stable option codes', () => {
  const script = read('pages/patient-triage/index.js')
  const template = read('pages/patient-triage/index.wxml')
  assert.doesNotMatch(script, /data\/questions/)
  assert.match(script, /getQuestionnaire/)
  assert.match(script, /option\.code|item\.code/)
  assert.match(script, /exclusive/)
  assert.match(script, /emergency/)
  assert.match(script, /showEmergencyNotice/)
  const emergencyBranch = script.slice(script.indexOf('if (hasEmergency)'), script.indexOf("if (this.currentStep ==="))
  assert.doesNotMatch(emergencyBranch, /submitTriage/)
  assert.match(template, /question\.type === 'integer'/)
  assert.match(template, /data-code/)
  const nextFlow = script.slice(script.indexOf('async next()'))
  assert.ok(
    nextFlow.indexOf('showEmergencyNotice()') < nextFlow.indexOf('this.persistAnswers()'),
    '紧急安全提示必须先于网络保存启动',
  )
})

test('patient result polls real jobs and exposes explicit failed retry', () => {
  const script = read('pages/patient-result/index.js')
  const template = read('pages/patient-result/index.wxml')
  assert.match(script, /getAnalysisJob/)
  assert.match(script, /retryAnalysis/)
  assert.match(script, /setTimeout/)
  assert.match(script, /onUnload/)
  assert.match(script, /onHide/)
  assert.match(script, /onShow/)
  assert.match(script, /if \(!job[^)]*\)[\s\S]{0,240}schedulePoll/)
  assert.match(template, /retry/)
})

test('patient review blocks submit until every server-required answer is present', () => {
  const script = read('pages/patient-review/index.js')
  const template = read('pages/patient-review/index.wxml')
  assert.match(script, /missingRequiredStep/)
  assert.match(script, /if \(!this\.data\.canSubmit\)/)
  assert.match(template, /!canSubmit/)
})

test('doctor queue logs out and consultation completion is one atomic mutation', () => {
  assert.match(read('pages/doctor-queue/index.js'), /logoutDoctor/)
  const script = read('pages/doctor-consultation/index.js')
  const completion = script.slice(script.indexOf('async complete()'))
  assert.match(completion, /completeConsultation\(this\.caseId, patch\)/)
  assert.doesNotMatch(completion, /saveConsultation\(this\.caseId, patch\)/)
  assert.match(script, /refreshDoctorCase/)
})

test('doctor result supports all revision fields and structured feedback', () => {
  const script = read('pages/doctor-result/index.js')
  const template = read('pages/doctor-result/index.wxml')
  assert.match(script, /doctor_notes/)
  assert.match(script, /submitFeedback/)
  assert.match(template, /data-field="doctor_notes"/)
  assert.match(template, /bindtap="submitFeedback"/)
})

test('doctor intake renders sanitized Agent and knowledge version provenance', () => {
  const template = read('pages/doctor-intake/index.wxml')
  assert.match(template, /clinicalAnalysis\.provenance/)
  assert.match(template, /kgVersion/)
  assert.match(template, /indexVersion/)
})

test('patient account restores draft progress or active analysis instead of always restarting', () => {
  const script = read('pages/patient-account/index.js')
  assert.match(script, /getPatientResume/)
  assert.match(script, /listPatientCases/)
  assert.match(script, /patient-result/)
  assert.match(script, /currentQuestionId/)
})

test('committed Mini project keeps publication URL checks enabled', () => {
  const project = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'project.config.json'), 'utf8'))
  assert.equal(project.setting.urlCheck, true)
  const runtime = read('config/runtime.js')
  assert.match(runtime, /resolveRuntimeConfig/)
  assert.match(runtime, /envVersion/)
})
