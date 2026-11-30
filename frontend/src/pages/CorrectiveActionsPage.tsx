import { useEffect, useState } from 'react'
import { actionsApi, collabApi } from '../api/endpoints'
import type { CorrectiveAction, StaffMember } from '../api/types'
import { useApiResource } from '../hooks/useApiResource'
import { ApiError } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { useMineSelection } from '../context/MineSelectionContext'
import { TimelineModal } from '../components/Timeline'
import {
  Badge, EmptyState, ErrorState, Loading, Modal, PageHeader, SeverityBadge, SimulatedDataNote, StatusBadge,
} from '../components/ui'

const EMPTY_FORM = { alert_id: '', incident_id: '', inspection_id: '', description: '', priority: 'medium', due_date: '', assigned_to_id: '' }
const DEPT_ROLE: Record<string, string> = { safety: 'safety_officer', environmental: 'environmental_officer' }
const LC_LABEL: Record<string, string> = {
  open: 'open', assigned: 'assigned', in_progress: 'in progress',
  submitted_for_verification: 'awaiting verification', overdue: 'overdue', completed: 'completed',
}

export default function CorrectiveActionsPage() {
  const { user } = useAuth()
  const { mineId } = useMineSelection()
  const { data, loading, error, refetch } = useApiResource(() => actionsApi.list({ limit: 100 }), [])
  const [showCreate, setShowCreate] = useState(false)
  const [form, setForm] = useState(EMPTY_FORM)
  const [staff, setStaff] = useState<StaffMember[]>([])
  const [formError, setFormError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const [timeline, setTimeline] = useState<string | null>(null)
  const [verifyFor, setVerifyFor] = useState<CorrectiveAction | null>(null)

  const readOnly = !user || user.role === 'admin' || user.role === 'government_officer'

  useEffect(() => {
    if (showCreate && mineId) collabApi.staff(mineId).then(setStaff).catch(() => setStaff([]))
  }, [showCreate, mineId])

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    setFormError(null)
    if (!form.description.trim() || (!form.alert_id && !form.incident_id && !form.inspection_id)) {
      setFormError('Description and an alert, incident or inspection ID are required.')
      return
    }
    if (!form.due_date) { setFormError('Due date is required.'); return }
    setBusy(true)
    try {
      await actionsApi.create({
        description: form.description,
        alert_id: form.alert_id || null,
        incident_id: form.incident_id || null,
        inspection_id: form.inspection_id || null,
        assigned_to_id: form.assigned_to_id || null,
        priority: form.priority as 'low' | 'medium' | 'high' | 'critical',
        due_date: new Date(form.due_date).toISOString(),
      })
      setShowCreate(false)
      setForm(EMPTY_FORM)
      refetch()
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Could not create action.')
    } finally {
      setBusy(false)
    }
  }

  async function run(id: string, fn: () => Promise<unknown>) {
    setBusyId(id)
    try { await fn(); refetch() } catch (err) { alert(err instanceof ApiError ? err.message : 'Update failed') } finally { setBusyId(null) }
  }

  /** Mirrors the backend: owning department's officer, never the assignee. */
  const canVerify = (a: CorrectiveAction) =>
    !!user && user.role === DEPT_ROLE[a.department ?? 'safety'] && a.assigned_to_id !== user.id

  if (loading) return <Loading />
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  const FILTERS = [
    { key: '', label: 'All' },
    { key: 'open_states', label: 'Open' },
    { key: 'submitted_for_verification', label: 'Awaiting verification' },
    { key: 'completed', label: 'Completed' },
    { key: 'overdue', label: 'Overdue' },
    { key: 'critical', label: 'Critical' },
  ] as const
  const lcOf = (a: CorrectiveAction) => a.lifecycle ?? a.status
  const filtered = (data?.items ?? []).filter((a) => {
    if (!filter) return true
    if (filter === 'open_states') return lcOf(a) !== 'completed'
    if (filter === 'critical') return a.priority === 'critical'
    return lcOf(a) === filter
  })

  return (
    <div className="page">
      <PageHeader
        title="Corrective Actions"
        subtitle="Linked to alerts, incidents and inspections · work is completed only after an authorised officer verifies it"
        actions={readOnly ? undefined : <button className="btn btn-primary" onClick={() => setShowCreate(true)}>+ New action</button>}
      />

      <div className="filter-bar" role="group" aria-label="Filter actions">
        {FILTERS.map((f) => (
          <button key={f.key}
            className={`btn btn-sm${filter === f.key ? ' btn-primary' : ''}`}
            aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}>
            {f.label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? <EmptyState title="No actions" message="No corrective actions match the selected filter." /> : (
        <div className="card">
          <table className="table">
            <thead><tr><th>Description</th><th>Source</th><th>Priority</th><th>Stage</th><th>Due</th><th>Actions</th></tr></thead>
            <tbody>
              {filtered.map((a) => {
                const lc = lcOf(a)
                const mineAssignee = !!user && a.assigned_to_id === user.id
                const src = a.alert_id ? `alert ${a.alert_id.slice(0, 8)}…` : a.incident_id ? `incident ${a.incident_id.slice(0, 8)}…` : `inspection ${a.inspection_id?.slice(0, 8)}…`
                return (
                  <tr key={a.id} className={lc === 'overdue' ? 'row-overdue' : undefined}>
                    <td>{a.description}{mineAssignee && <> <Badge text="ASSIGNED TO ME" tone="info" /></>}
                      {a.verification_notes && <><br /><small className="muted">Verifier: {a.verification_notes}</small></>}</td>
                    <td><small>{src}</small></td>
                    <td><SeverityBadge value={a.priority} /></td>
                    <td><StatusBadge value={lc === 'submitted_for_verification' ? 'pending' : lc === 'assigned' || lc === 'open' ? 'pending' : lc} /> <small>{LC_LABEL[lc] ?? lc}</small></td>
                    <td><small>{new Date(a.due_date).toLocaleDateString()}</small></td>
                    <td className="table-actions">
                      {!readOnly && ['open', 'assigned'].includes(lc) && (
                        <button className="btn btn-sm" disabled={busyId === a.id}
                          onClick={() => run(a.id, () => actionsApi.update(a.id, { status: 'in_progress' }))}>Start</button>
                      )}
                      {!readOnly && ['open', 'assigned', 'in_progress', 'overdue'].includes(lc) && (
                        <button className="btn btn-sm" disabled={busyId === a.id}
                          onClick={() => {
                            const notes = window.prompt('What was done? (shown to the verifier)') ?? undefined
                            run(a.id, () => actionsApi.submit(a.id, notes))
                          }}>Submit for verification</button>
                      )}
                      {!readOnly && lc === 'submitted_for_verification' && canVerify(a) && (
                        <button className="btn btn-sm btn-success" onClick={() => setVerifyFor(a)}>Verify…</button>
                      )}
                      <button className="btn btn-sm" onClick={() => setTimeline(a.id)}>Timeline</button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {timeline && <TimelineModal entityType="corrective_action" entityId={timeline} onClose={() => setTimeline(null)} />}
      {verifyFor && (
        <VerifyModal action={verifyFor} onClose={() => setVerifyFor(null)}
          onDone={() => { setVerifyFor(null); refetch() }} />
      )}
      {showCreate && (
        <Modal title="New corrective action" onClose={() => setShowCreate(false)}>
          <form onSubmit={handleCreate} className="form-grid">
            <label>Description<textarea rows={2} value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <div className="form-row">
              <label>Alert ID<input value={form.alert_id} onChange={(e) => setForm({ ...form, alert_id: e.target.value })} placeholder="from the Alerts page" /></label>
              <label>or Incident ID<input value={form.incident_id} onChange={(e) => setForm({ ...form, incident_id: e.target.value })} /></label>
              <label>or Inspection ID<input value={form.inspection_id} onChange={(e) => setForm({ ...form, inspection_id: e.target.value })} /></label>
            </div>
            <div className="form-row">
              <label>Responsible person
                <select value={form.assigned_to_id} onChange={(e) => setForm({ ...form, assigned_to_id: e.target.value })}>
                  <option value="">Unassigned</option>
                  {staff.map((s) => <option key={s.id} value={s.id}>{s.name} — {s.role.replace(/_/g, ' ')}</option>)}
                </select>
              </label>
              <label>Priority
                <select value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>
                  <option value="low">low</option><option value="medium">medium</option>
                  <option value="high">high</option><option value="critical">critical</option>
                </select>
              </label>
              <label>Due date<input type="date" value={form.due_date}
                onChange={(e) => setForm({ ...form, due_date: e.target.value })} /></label>
            </div>
            {formError && <div className="form-error" role="alert">{formError}</div>}
            <button className="btn btn-primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Create action'}</button>
          </form>
        </Modal>
      )}
      <SimulatedDataNote />
    </div>
  )
}

function VerifyModal({ action, onClose, onDone }: { action: CorrectiveAction; onClose: () => void; onDone: () => void }) {
  const [notes, setNotes] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function go(approve: boolean) {
    setBusy(true); setErr(null)
    try { await actionsApi.verify(action.id, approve, notes); onDone() }
    catch (x) { setErr(x instanceof ApiError ? x.message : 'Failed') } finally { setBusy(false) }
  }
  return (
    <Modal title="Verify corrective action" onClose={onClose}>
      <p>{action.description}</p>
      <div className="form-grid">
        <label>Verification notes<textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)}
          placeholder="What did you check on site?" /></label>
        {err && <div className="form-error" role="alert">{err}</div>}
        <div style={{ display: 'flex', gap: 8 }}>
          <button className="btn btn-success" disabled={busy} onClick={() => go(true)}>Approve — complete</button>
          <button className="btn" disabled={busy} onClick={() => go(false)}>Request rework</button>
        </div>
      </div>
    </Modal>
  )
}
