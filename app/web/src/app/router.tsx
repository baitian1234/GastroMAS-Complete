import { createBrowserRouter } from 'react-router-dom'
import { AnswerReview } from '../features/patient/AnswerReview'
import { PatientResultPage } from '../features/patient/PatientResult'
import { PatientWelcome } from '../features/patient/PatientWelcome'
import { QuestionCanvas } from '../features/patient/QuestionCanvas'
import { DoctorShell } from '../features/doctor/DoctorShell'
import { RoleEntrance } from './RoleEntrance'

export const appRouter = createBrowserRouter([
  { path: '/', element: <RoleEntrance /> },
  { path: '/patient', element: <PatientWelcome /> },
  { path: '/patient/triage/:sessionId', element: <QuestionCanvas /> },
  { path: '/patient/review/:sessionId', element: <AnswerReview /> },
  { path: '/patient/result/:caseId', element: <PatientResultPage /> },
  { path: '/doctor', element: <DoctorShell /> },
  { path: '/doctor/cases/:caseId', element: <DoctorShell /> },
  { path: '*', element: <RoleEntrance /> },
])
