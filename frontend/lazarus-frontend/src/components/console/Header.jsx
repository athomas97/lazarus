import { TABS } from '../../mock/demoData.js'

export default function Header({ tab, onTab, onReset }) {
  return (
    <header className="lz-header">
      <div className="lz-brand">
        <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true">
          <rect width="30" height="30" rx="8" fill="#FF6B5E" />
          <path
            d="M4 16h6l2-6 4 12 3-8 2 2h5"
            fill="none"
            stroke="#0E1014"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <div className="lz-wordmark">LAZARUS</div>
        <div className="lz-muted lz-small">Life support for dealerships · demo data</div>
      </div>

      <nav className="lz-tabs" aria-label="Views">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`lz-tab${tab === t.id ? ' is-active' : ''}`}
            aria-current={tab === t.id ? 'page' : undefined}
            onClick={() => onTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <button type="button" className="lz-btn lz-btn-outline" onClick={onReset}>
        Reset demo
      </button>
    </header>
  )
}
