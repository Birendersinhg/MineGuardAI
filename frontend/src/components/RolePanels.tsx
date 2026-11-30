import { collabApi } from '../api/endpoints'
import { useApiResource } from '../hooks/useApiResource'
import { Badge, StatCard } from './ui'

const TONE: Record<string, 'default' | 'warn' | 'danger' | 'ok'> = { neutral: 'default', warn: 'warn', danger: 'danger' }

/** Role-specific operational panels; every number comes from real, mine-scoped queries. */
export default function RolePanels({ mineId }: { mineId: string | null }) {
  const { data, loading, error } = useApiResource(() => collabApi.rolePanels(mineId || undefined), [mineId])
  if (loading || error || !data || data.metrics.length === 0) return null
  const title: Record<string, string> = {
    safety_officer: 'Safety responsibilities', environmental_officer: 'Environmental responsibilities',
    mine_manager: 'Mine operations — pending work', government_officer: 'Regulatory oversight',
  }
  return (
    <section aria-label="Role panels" style={{ marginBottom: '1rem' }}>
      <h3 style={{ margin: '0 0 .5rem' }}>{title[data.role] ?? 'My responsibilities'}</h3>
      <div className="stat-grid">
        {data.metrics.map((m) => (
          <StatCard key={m.key} label={m.label} value={m.value}
            tone={m.value === 0 ? 'ok' : TONE[m.tone]} flash={m.tone === 'danger' && m.value > 0} />
        ))}
      </div>
      {data.by_department && (
        <div className="card" style={{ marginTop: '.75rem', padding: '.75rem 1rem' }}>
          <strong>Pending work by department</strong>
          <table className="table" style={{ marginTop: '.5rem' }}>
            <thead><tr><th>Department</th><th>Open alerts</th><th>Open incidents</th><th>Open actions</th></tr></thead>
            <tbody>
              {Object.entries(data.by_department).map(([d, v]) => (
                <tr key={d}><td>{d}</td><td>{v.alerts}</td><td>{v.incidents}</td><td>{v.actions}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.latest_readings && data.latest_readings.length > 0 && (
        <div className="card" style={{ marginTop: '.75rem', padding: '.75rem 1rem' }}>
          <strong>Latest environmental readings</strong>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: '.5rem' }}>
            {data.latest_readings.map((r) => (
              <Badge key={r.parameter} tone={r.status === 'violation' ? 'danger' : 'ok'}
                text={`${r.parameter}: ${r.value} ${r.unit}`} />
            ))}
          </div>
        </div>
      )}
      {data.mines && (
        <div className="card" style={{ marginTop: '.75rem', padding: '.75rem 1rem' }}>
          <strong>Mines under oversight</strong>
          <table className="table" style={{ marginTop: '.5rem' }}>
            <thead><tr><th>Mine</th><th>Open alerts</th><th>Critical</th><th>Unresolved incidents</th><th>Overdue actions</th></tr></thead>
            <tbody>
              {data.mines.map((m) => (
                <tr key={m.mine_id}><td>{m.mine}</td><td>{m.open_alerts}</td><td>{m.critical_alerts}</td>
                  <td>{m.unresolved_incidents}</td><td>{m.overdue_actions}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
