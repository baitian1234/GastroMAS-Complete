import { RouterProvider } from 'react-router-dom'
import { appRouter } from './app/router'
import { ServiceProvider } from './app/providers'

export function App() {
  return (
    <ServiceProvider>
      <RouterProvider router={appRouter} />
    </ServiceProvider>
  )
}

export default App
