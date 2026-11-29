import './ConsoleDemo.css'
import AgentActivity from './components/console/AgentActivity.jsx'
import AskBar from './components/console/AskBar.jsx'
import Dashboard from './components/console/Dashboard.jsx'
import Header from './components/console/Header.jsx'
import LeadPulse from './components/console/LeadPulse.jsx'
import ServiceBay from './components/console/ServiceBay.jsx'
import { useDemo } from './hooks/useDemo.js'
import { getStats } from './mock/demoData.js'

// The original design demo is available separately from the API-backed Console.
function App() {
  const demo = useDemo()

  return (
    <div className="lz-app">
      <Header tab={demo.tab} onTab={demo.setTab} onReset={demo.reset} />
      <AskBar key={demo.resets} onAsk={demo.findParts} />

      <div className="lz-layout">
        <main className="lz-main">
          {demo.tab === 'pulse' && <LeadPulse j={demo.j} onRevive={demo.reviveJake} onApprove={demo.approveJake} />}
          {demo.tab === 'service' && <ServiceBay m={demo.m} onFindParts={demo.findParts} onUseDonor={demo.reserveDonor} />}
          {demo.tab === 'dash' && <Dashboard stats={getStats(demo.j, demo.m)} />}
        </main>
        <AgentActivity log={demo.log} />
      </div>
    </div>
  )
}

export default App
