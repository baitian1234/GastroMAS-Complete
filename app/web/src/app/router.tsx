import { createBrowserRouter } from 'react-router-dom'
import { DoctorShell } from '../features/doctor/DoctorShell'
import { PatientClarificationChat } from '../features/patient/PatientClarificationChat'
import { PatientComplaintChat } from '../features/patient/PatientComplaintChat'
import { PatientMedicalRecord } from '../features/patient/PatientMedicalRecord'
import { PatientResultPage } from '../features/patient/PatientResult'
import { PatientWelcome } from '../features/patient/PatientWelcome'
import { PatientLegacyRouteRedirect } from './PatientLegacyRouteRedirect'
import { RoleEntrance } from './RoleEntrance'

export const appRouter = createBrowserRouter([
  { path: '/', element: <RoleEntrance /> },
  { path: '/patient', element: <PatientWelcome /> },
  { path: '/patient/complaint/:caseId', element: <PatientComplaintChat /> },
  { path: '/patient/cases/:caseId/clarify', element: <PatientClarificationChat /> },
  { path: '/patient/cases/:caseId/record', element: <PatientMedicalRecord /> },
  {
    path: '/patient/triage/:sessionId',
    element: <PatientLegacyRouteRedirect target="complaint" />,
  },
  {
    path: '/patient/review/:sessionId',
    element: <PatientLegacyRouteRedirect target="complaint" />,
  },
  { path: '/patient/result/:caseId', element: <PatientResultPage /> },
  { path: '/doctor', element: <DoctorShell /> },
  { path: '/doctor/cases/:caseId', element: <DoctorShell /> },
  { path: '*', element: <RoleEntrance /> },
])
