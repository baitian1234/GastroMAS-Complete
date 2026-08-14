import { beforeEach, describe, expect, it } from 'vitest'
import { LocalCaseRepository, type StoredState } from '../test/fixtures/localCaseRepository'

function emptyState(): StoredState {
  return {
    version: 1,
    scenarioId: 'routine-digestive',
    cases: [],
    attemptCount: 0,
    nextSessionNumber: 1,
  }
}

describe('LocalCaseRepository', () => {
  beforeEach(() => localStorage.clear())

  it('round-trips the versioned state', () => {
    const repository = new LocalCaseRepository(localStorage)
    repository.write(emptyState())

    expect(repository.read()).toEqual(emptyState())
    expect(localStorage.getItem('gastromas-web:v1')).toContain('routine-digestive')
  })

  it('rejects an incompatible version without silently clearing it', () => {
    localStorage.setItem('gastromas-web:v1', JSON.stringify({ ...emptyState(), version: 0 }))
    const repository = new LocalCaseRepository(localStorage)

    expect(() => repository.read()).toThrow('本地数据版本不兼容')
    expect(localStorage.getItem('gastromas-web:v1')).not.toBeNull()
  })

  it('resets only the GastroMAS namespace', () => {
    localStorage.setItem('unrelated', 'keep')
    const repository = new LocalCaseRepository(localStorage)
    repository.write(emptyState())
    repository.reset()

    expect(repository.read()).toBeNull()
    expect(localStorage.getItem('unrelated')).toBe('keep')
  })
})
