import { useEffect, useState } from 'react'
import { incidentsApi } from '../api/endpoints'
import type { Incident } from '../api/types'
import { useApiResource } from '../hooks/useApiResource'
import { ApiError } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { useMineSelection } from '../context/MineSelectionContext'
import { TimelineModal } from '../components/Timeline'
import {
  Badge, EmptyState, ErrorState, Loading, Modal, PageHeader, SeverityBadge, SimulatedDataNote, StatusBadge,
} from '../components/ui'

const EMPTY_FORM = { title: '', description: '', category: 'other', severity: 'medium', mine_id: '', location: '' }
const DEPT_ROLE: Record<string, string> = { safety: 'safety_officer', environmental: 'environmental_officer' }

export default function IncidentsPage() {
  const { user } = useAuth()
  const { mineId, mines } = useMineSelection()
  const { data, loading, error, refetch } = useApiResource(() => incidentsApi.list({ limit: 100 }), [])
  const [showCreate, setShowCreate] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)
  const [formError, setFormError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [timeline, setTimeline] = useState<string | null>(null)

  useEffect(() => { if (mineId) setForm((f) => (f.mine_id ? f : { ...f, mine_id: mineId })) }, [mineId])

  const canReport = !!user && ['mine_manager', 'safety_officer', 'environmental_officer'].includes(user.role)

  /** officer = owning department; manager = mine manager; null = view only. Backend enforces. */
  function levelFor(i: Incident): 'officer' | 'manager' | null {
    if (!user) return null
    const dept = i.department ?? (i.category === 'gas' ? 'environmental' : 'safety')
    if (user.role === DEPT_ROLE[dept]) return 'officer'
    if (user.role === 'mine_manager') return 'manager'
    return null
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    setFormError(null)
    if (!form.title.trim() || !form.mine_id) {
      setFormError('Title and mine are required.')
      return
    }
    setBusy(true)
    try {
      await incidentsApi.create({
        title: form.title, description: form.description || null, location: form.location || null,
        category: form.category, severity: form.severity as 'low' | 'medium' | 'high' | 'critical',
        mine_id: form.mine_id,
      })
      setShowCreate(false)
      setForm({ ...EMPTY_FORM, mine_id: mineId ?? '' })
      refetch()
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Could not create incident.')
    } finally {
      setBusy(false)
    }
  }

  async function setStatus(id: string, next: Incident['status']) {
    setBusyId(id)
    try {
      await incidentsApi.update(id, { status: next })
      refetch()
    } catch (err) {
      alert(err instanceof ApiError ? err.message : 'Update failed')
    } finally {
      setBusyId(null)
    }
  }

  if (loading) return <Loading />
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  return (
    <div className="page">
      <PageHeader
        title="Incidents & reports"
        subtitle="Report a problem · the responsible department investigates, resolves and closes it · the mine manager keeps visibility"
        actions={canReport ? <button className="btn btn-primary" onClick={() => setShowCreate(true)}>+ Report incident</button> : undefined}
      />

      {(data?.items.length ?? 0) === 0 ? <EmptyState message="No incidents recorded." /> : (
        <div className="card">
          <table className="table">
            <thead><tr><th>Report</th><th>Category</th><th>Severity</th><th>Status</th><th>Department</th><th>Occurred</th><th>Actions</th></tr></thead>
            <tbody>
              {data!.items.map((i) => {
                const level = levelFor(i)
                const mine = i.reported_by_id && user && i.reported_by_id === user.id
                return (
                  <tr key={i.id}>
                    <td>{i.title}{mine && <> <Badge text="MY REPORT" tone="info" /></>}
                      {i.location && <><br /><small className="muted">Location: {i.location}</small></>}
                      {i.description && <><br /><small className="muted">{i.description}</small></>}</td>
                    <td>{i.category.replace(/_/g, ' ')}</td>
                    <td><SeverityBadge value={i.severity} /></td>
                    <td><StatusBadge value={i.status} /></td>
                    <td><small>{i.department ?? (i.category === 'gas' ? 'environmental' : 'safety')}</small></td>
                    <td><small>{new Date(i.occurred_at).toLocaleDateString()}</small></td>
                    <td className="table-actions">
                      {level && i.status === 'open' && (
                        <button className="btn btn-sm" disabled={busyId === i.id} onClick={() => setStatus(i.id, 'investigating')}>Investigate</button>
                      )}
                      {level && i.status === 'investigating' && (
                        <button className="btn btn-sm" disabled={busyId === i.id} onClick={() => setStatus(i.id, 'action_required')}>Action required</button>
                      )}
                      {level === 'officer' && ['investigating', 'action_required'].includes(i.status) && (
                        <button className="btn btn-sm btn-success" disabled={busyId === i.id} onClick={() => setStatus(i.id, 'resolved')}>Resolve</button>
                      )}
                      {level === 'officer' && i.status === 'resolved' && (
                        <button className="btn btn-sm" disabled={busyId === i.id} onClick={() => setStatus(i.id, 'closed')}>Verify & close</button>
                      )}
                      <button className="btn btn-sm" onClick={() => setTimeline(i.id)}>Timeline</button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {timeline && <TimelineModal entityType="incident" entityId={timeline} onClose={() => setTimeline(null)} />}
      {showCreate && (
        <Modal title="Report incident" onClose={() => setShowCreate(false)}>
          <form onSubmit={handleCreate} className="form-grid">
            <label>Title<input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
            <label>Description<textarea rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <div className="form-row">
              <label>Category
                <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
                  <option value="fall_of_ground">fall of ground</option><option value="machinery">machinery</option>
                  <option value="vehicle">vehicle</option><option value="gas">gas / environmental hazard</option>
                  <option value="fire">fire</option><option value="electrical">electrical</option>
                  <option value="other">other</option>
                </select>
              </label>
              <label>Severity
                <select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                  <option value="low">low</option><option value="medium">medium</option>
                  <option value="high">high</option><option value="critical">critical</option>
                </select>
              </label>
            </div>
            <div className="form-row">
              <label>Mine
                <select value={form.mine_id} onChange={(e) => setForm({ ...form, mine_id: e.target.value })}>
                  <option value="">Select a mine…</option>
                  {mines.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
                </select>
              </label>
              <label>Location<input value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} placeholder="e.g. Panel 3, Shaft 2" /></label>
            </div>
            <p className="muted" style={{ margin: 0, fontSize: 12 }}>
              Gas / environmental hazards go to the Environmental Officer; everything else to the Safety Officer. The mine manager is always informed.
            </p>
            {formError && <div className="form-error" role="alert">{formError}</div>}
            <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Report incident'}</button>
          </form>
        </Modal>
      )}
      <SimulatedDataNote />
    </div>
  )
}
