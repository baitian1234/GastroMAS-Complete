import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { PatientLegacyRouteRedirect } from './PatientLegacyRouteRedirect'

const CASE_ID = '123e4567-e89b-42d3-a456-426614174000'

describe('PatientLegacyRouteRedirect', () => {
  it.each([
    `/patient/triage/${CASE_ID}`,
    `/patient/review/${CASE_ID}`,
  ])('redirects the legacy questionnaire route %s to complaint entry', async (path) => {
    render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/patient/triage/:sessionId"
            element={<PatientLegacyRouteRedirect target="complaint" />}
          />
          <Route
            path="/patient/review/:sessionId"
            element={<PatientLegacyRouteRedirect target="complaint" />}
          />
          <Route path="/patient/complaint/:caseId" element={<h1>主诉录入</h1>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: '主诉录入' })).toBeInTheDocument()
    expect(screen.queryByText(/问卷|提交前核对|导诊结果/)).not.toBeInTheDocument()
  })

  it('redirects the legacy result route to the electronic record', async () => {
    render(
      <MemoryRouter initialEntries={[`/patient/result/${CASE_ID}`]}>
        <Routes>
          <Route
            path="/patient/result/:caseId"
            element={<PatientLegacyRouteRedirect target="record" />}
          />
          <Route path="/patient/cases/:caseId/record" element={<h1>电子病例</h1>} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: '电子病例' })).toBeInTheDocument()
    expect(screen.queryByText(/问卷|继续完整导诊|导诊结果/)).not.toBeInTheDocument()
  })
})
