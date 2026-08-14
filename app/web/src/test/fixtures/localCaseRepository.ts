import type { ScenarioId } from './scenarios'
import type { TriageCase } from '../../domain/triage/types'

const STORAGE_KEY = 'gastromas-web:v1'

export interface StoredState {
  version: 1
  scenarioId: ScenarioId
  cases: TriageCase[]
  attemptCount: number
  nextSessionNumber: number
}

export class LocalCaseRepository {
  private readonly storage: Storage

  constructor(storage: Storage) {
    this.storage = storage
  }

  read(): StoredState | null {
    const raw = this.storage.getItem(STORAGE_KEY)
    if (!raw) return null

    let value: Partial<StoredState>
    try {
      value = JSON.parse(raw) as Partial<StoredState>
    } catch {
      throw new Error('本地数据无法读取')
    }

    if (
      value.version !== 1 ||
      typeof value.scenarioId !== 'string' ||
      !Array.isArray(value.cases) ||
      typeof value.attemptCount !== 'number' ||
      typeof value.nextSessionNumber !== 'number'
    ) {
      throw new Error('本地数据版本不兼容')
    }

    return value as StoredState
  }

  write(state: StoredState): void {
    this.storage.setItem(STORAGE_KEY, JSON.stringify(state))
  }

  reset(): void {
    this.storage.removeItem(STORAGE_KEY)
  }
}
