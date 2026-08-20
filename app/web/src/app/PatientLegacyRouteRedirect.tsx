import { Navigate, useParams } from 'react-router-dom'

export function PatientLegacyRouteRedirect({
  target,
}: {
  target: 'complaint' | 'record'
}) {
  const { caseId, sessionId } = useParams()
  const id = caseId ?? sessionId
  if (!id) return <Navigate replace to="/patient" />
  const destination = target === 'record'
    ? `/patient/cases/${id}/record`
    : `/patient/complaint/${id}`
  return <Navigate replace to={destination} />
}
