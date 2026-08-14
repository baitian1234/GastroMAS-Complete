import { useRef, type ReactNode } from 'react'
import { runtimeConfig } from '../config/runtime'
import { ApiTriageService } from '../services/ApiTriageService'
import type { RemoteTriageService } from '../services/TriageService'
import { HttpClient } from '../services/httpClient'
import { PatientResumeRepository } from '../services/patientResumeRepository'
import { ServiceContext } from './serviceContext'

export function ServiceProvider({
  children,
  service,
}: {
  children: ReactNode
  service?: RemoteTriageService
}) {
  const runtime = useRef<RemoteTriageService | null>(null)
  if (!runtime.current) {
    runtime.current = service ?? new ApiTriageService(
      new HttpClient({
        baseUrl: runtimeConfig.apiBaseUrl,
        timeoutMs: runtimeConfig.requestTimeoutMs,
        getRetries: runtimeConfig.getRetries,
      }),
      new PatientResumeRepository(window.localStorage),
    )
  }
  const activeService = service ?? runtime.current

  return (
    <ServiceContext.Provider value={activeService}>
      {children}
    </ServiceContext.Provider>
  )
}
