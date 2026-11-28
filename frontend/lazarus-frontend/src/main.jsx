import { StrictMode, Suspense, lazy } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

const ConsoleDemo = lazy(() => import('./ConsoleDemo.jsx'))
const useConsoleDemo = new URLSearchParams(window.location.search).get('demo') === 'console'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    {useConsoleDemo ? (
      <Suspense fallback={<p>Loading console demo…</p>}>
        <ConsoleDemo />
      </Suspense>
    ) : <App />}
  </StrictMode>,
)
