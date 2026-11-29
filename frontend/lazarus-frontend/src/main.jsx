import { StrictMode, Suspense, lazy } from 'react'
import { createRoot } from 'react-dom/client'
import '@mantine/core/styles.css'
import '@mantine/charts/styles.css'
import './index.css'
import App from './App.jsx'

const ConsoleDemo = lazy(() => import('./ConsoleDemo.jsx'))
const useMockDemo = new URLSearchParams(window.location.search).get('demo') === 'mock'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    {useMockDemo ? (
      <Suspense fallback={<p>Loading console demo…</p>}>
        <ConsoleDemo />
      </Suspense>
    ) : <App />}
  </StrictMode>,
)
