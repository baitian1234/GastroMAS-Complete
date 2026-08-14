import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { ApiProblemError } from '../../api/problem'
import { DoctorLogin } from './DoctorLogin'

describe('DoctorLogin', () => {
  it('authenticates with an access code and does not echo it after success', async () => {
    const user = userEvent.setup()
    const onLogin = vi.fn().mockResolvedValue(undefined)
    render(<MemoryRouter><DoctorLogin onLogin={onLogin} /></MemoryRouter>)

    await user.type(screen.getByLabelText('医生访问码'), 'clinic-secret')
    await user.click(screen.getByRole('button', { name: '进入工作台' }))

    expect(onLogin).toHaveBeenCalledWith('clinic-secret')
    expect(screen.queryByDisplayValue('clinic-secret')).not.toBeInTheDocument()
  })

  it('shows a registered 401 message and request id without raw server text', async () => {
    const user = userEvent.setup()
    const onLogin = vi.fn().mockRejectedValue(new ApiProblemError(401, {
      code: 'AUTHENTICATION_FAILED',
      message: 'raw token=secret',
      retryable: false,
      requestId: 'login-request-1',
    }))
    render(<MemoryRouter><DoctorLogin onLogin={onLogin} /></MemoryRouter>)

    await user.type(screen.getByLabelText('医生访问码'), 'wrong-code')
    await user.click(screen.getByRole('button', { name: '进入工作台' }))

    expect(screen.getByRole('alert')).toHaveTextContent('访问码不正确')
    expect(screen.getByRole('alert')).toHaveTextContent('login-request-1')
    expect(screen.queryByText(/token=secret/)).not.toBeInTheDocument()
  })

  it('shows a fixed 403 safety message without server details', async () => {
    const user = userEvent.setup()
    const onLogin = vi.fn().mockRejectedValue(new ApiProblemError(403, {
      code: 'CSRF_VALIDATION_FAILED',
      message: 'origin=https://internal.example token=secret',
      retryable: false,
      requestId: 'login-request-403',
    }))
    render(<MemoryRouter><DoctorLogin onLogin={onLogin} /></MemoryRouter>)

    await user.type(screen.getByLabelText('医生访问码'), 'a-code')
    await user.click(screen.getByRole('button', { name: '进入工作台' }))

    expect(screen.getByRole('alert')).toHaveTextContent('请求安全验证失败')
    expect(screen.getByRole('alert')).toHaveTextContent('login-request-403')
    expect(screen.queryByText(/internal\.example|token=secret/)).not.toBeInTheDocument()
  })
})
