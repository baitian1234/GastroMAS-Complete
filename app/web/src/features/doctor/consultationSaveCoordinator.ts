import type { ConsultationRecord } from '../../domain/triage/types'

export type ConsultationPatch = Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>

export interface SaveCoordinator<Result> {
  enqueue(patch: ConsultationPatch): Promise<Result>
  flush(patch: ConsultationPatch): Promise<Result>
}

export function createSaveCoordinator<Result>(
  save: (patch: ConsultationPatch) => Promise<Result>,
): SaveCoordinator<Result> {
  let latest: ConsultationPatch | null = null
  let running: Promise<Result> | null = null

  const drain = async (): Promise<Result> => {
    let result!: Result
    let called = false
    while (latest) {
      const patch = latest
      latest = null
      called = true
      result = await save(patch)
    }
    if (!called) throw new Error('save coordinator has no pending draft')
    return result
  }
  const start = (): Promise<Result> => {
    if (running) return running
    const task = drain()
    running = task
    void task.then(
      () => { if (running === task) running = null },
      () => { if (running === task) running = null },
    )
    return task
  }
  const queue = (patch: ConsultationPatch) => {
    latest = { ...patch }
    return start()
  }
  return { enqueue: queue, flush: queue }
}
