import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ServiceProvider } from './providers'
import { useTriageService } from './serviceContext'

type Fetcher = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
const CASE_ID = '52a42fc7-e3d3-4f56-bda8-2f43182f0992'

function RuntimeProbe() {
  const service = useTriageService()
  return (
    <button type="button" onClick={() => void service.createSession()}>
      create patient case
    </button>
  )
}

describe('ServiceProvider runtime default', () => {
  beforeEach(() => {
    localStorage.clear()
    document.cookie = 'gastromas_patient_csrf=patient-csrf; path=/'
  })

  afterEach(() => vi.unstubAllGlobals())

  it('uses the real same-origin API service unless a test explicitly injects a service', async () => {
    const fetcher = vi.fn<Fetcher>(async () =>
      new Response(JSON.stringify({
        case: {
          id: CASE_ID,
          status: 'draft',
          analysisStatus: 'not_started',
          urgency: 'routine',
          department: null,
          departmentCode: null,
          action: null,
          possibleDirections: [],
          recommendedExams: [],
          management: [],
          preparation: [],
          safetyNotice: '如症状加重请线下就医。',
          job: null,
          updatedAt: '2026-07-12T01:00:00Z',
          revision: 0,
        },
        expiresAt: '2026-07-12T02:00:00Z',
        questionnaire: { schemaVersion: 'gastro-intake-v1', questions: [] },
      }), { headers: { 'Content-Type': 'application/json' } }),
    )
    vi.stubGlobal('fetch', fetcher)
    const user = userEvent.setup()

    render(<ServiceProvider><RuntimeProbe /></ServiceProvider>)
    await user.click(screen.getByRole('button', { name: 'create patient case' }))

    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(1))
    const [url, init] = fetcher.mock.calls[0]
    expect(url).toBe('/api/v1/patient/cases')
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' })
    expect(new Headers(init?.headers).get('X-CSRF-Token')).toBe('patient-csrf')
  })
})
