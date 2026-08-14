import { createContext, useContext } from 'react'
import type { RemoteTriageService } from '../services/TriageService'

export const ServiceContext = createContext<RemoteTriageService | null>(null)

export function useTriageService(): RemoteTriageService {
  const service = useContext(ServiceContext)
  if (!service) throw new Error('useTriageService 必须在 ServiceProvider 中使用')
  return service
}
