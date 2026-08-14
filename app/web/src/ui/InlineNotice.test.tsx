import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { InlineNotice } from './InlineNotice'

describe('InlineNotice', () => {
  it('uses an alert role and visible label for medical warnings', () => {
    render(
      <InlineNotice tone="danger" title="接诊前先确认">
        需先核对当前血压和心率。
      </InlineNotice>,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('接诊前先确认')
    expect(screen.getByText('需先核对当前血压和心率。')).toBeInTheDocument()
  })
})
