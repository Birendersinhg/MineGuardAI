import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { alertsApi, collabApi } from '../api/endpoints'
import type { Alert, AlertLifecycle, StaffMember } from '../api/types'
import { useApiResource } from '../hooks/useApiResource'
import { ApiError } from '../api/client'
import { useAuth } from '../context/AuthContext'
import { TimelineModal } from '../components/Timeline'
import { Badge, EmptyState, ErrorState, Loading, Modal, PageHeader, SeverityBadge, SimulatedDataNote, StatusBadge } from '../components/ui'

const DEPT_ROLE: Record<string, string> = { safety: 'safety_officer', environmental: 'environmental_officer' }
const LIFECYCLE_LABEL: Record<AlertLifecycle, string> = {
  new: 'new', acknowledged: 'acknowledged', investigating: 'investigating',
  action_required: 'action required', pending_verification: 'pending verification',
  resolved: 'resolved', dismissed: 'dismissed',
}

/** Next lifecycle step offered to the user. The BACKEND enforces the same rules. */
function nextStep(lc: AlertLifecycle, level: 'officer' | 'manager' | null) {
  if (!level) return null
  switch (lc) {
    case 'new': return { to: 'acknowledged' as const, label: 'Acknowledge' }
    case 'acknowledged': return { to: 'investigating' as const, label: 'Start investigation' }
    case 'investigating': return { to: 'action_required' as const, label: 'Action required' }
    case 'action_required': return { to: 'pending_verification' as const, label: 'Submit for verification' }
    case 'pending_verification':
      return level === 'officer' ? { to: 'resolved' as const, label: 'Verify & resolve' } : null
    default: return null
  }
}

export default function AlertsPage() {
  const { user } = useAuth()
  const [params] = useSearchParams()
  const focus = params.get('focus')
  const [status, setStatus] = useState('')
  const [severity, setSeverity] = useState('')
  const [page, setPage] = useState(0)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [timeline, setTimeline] = useState<string | null>(focus)
  const [dismissFor, setDismissFor] = useState<Alert | null>(null)
  const [assignFor, setAssignFor] = useState<Alert | null>(null)
  const [noteFor, setNoteFor] = useState<{ alert: Alert; to: NonNullable<ReturnType<typeof nextStep>>['to'] } | null>(null)
  const LIMIT = 20

  const { data, loading, error, refetch } = useApiResource(
    () => alertsApi.list({ status: status || undefined, severity: severity || undefined, sort: 'created_at', order: 'desc', skip: page * LIMIT, limit: LIMIT }),
    [status, severity, page],
  )

  const levelFor = (a: Alert): 'officer' | 'manager' | null => {
    if (!user) return null
    const dept = a.department ?? (a.alert_type === 'environmental' || a.alert_type === 'compliance' ? 'environmental' : 'safety')
    if (user.role === DEPT_ROLE[dept]) return 'officer'
    if (user.role === 'mine_manager') return 'manager'
    return null
  }

  async function run(id: string, fn: () => Promise<unknown>) {
    setBusyId(id)
    try { await fn(); refetch() } catch (err) { alert(err instanceof ApiError ? err.message : 'Update failed') } finally { setBusyId(null) }
  }

  const readOnly = user?.role === 'government_officer'

  return (
    <div className="page">
      <PageHeader
        title="Alerts"
        subtitle={readOnly ? 'Oversight view — alerts across your assigned mines (read-only)'
          : 'Routed to the responsible department · every step is recorded in the activity timeline'}
        actions={<Badge text={`${data?.total ?? 0} TOTAL`} tone="muted" />}
      />

      <div className="filter-bar">
        <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(0) }} aria-label="Status">
          <option value="">All statuses</option>
          <option value="new">new</option><option value="acknowledged">acknowledged</option>
          <option value="investigating">investigating (incl. action / verification)</option><option value="resolved">resolved / dismissed</option>
        </select>
        <select value={severity} onChange={(e) => { setSeverity(e.target.value); setPage(0) }} aria-label="Severity">
          <option value="">All severities</option>
          <option value="critical">critical</option><option value="high">high</option>
          <option value="medium">medium</option><option value="low">low</option>
        </select>
      </div>

      {loading ? <Loading /> : error ? <ErrorState message={error} onRetry={refetch} /> : (
        <div className="card">
          {(data?.items.length ?? 0) === 0 ? <EmptyState message="No alerts match the filters." /> : (
            <table className="table">
              <thead><tr><th>Alert</th><th>Severity</th><th>Stage</th><th>Department</th><th>Raised</th><th>Actions</th></tr></thead>
              <tbody>
                {data!.items.map((a) => {
                  const lc = (a.lifecycle ?? a.status) as AlertLifecycle
                  const level = levelFor(a)
                  const step = nextStep(lc, level)
                  const closed = lc === 'resolved' || lc === 'dismissed'
                  return (
                    <tr key={a.id} className={a.severity === 'critical' && lc === 'new' ? 'row-critical' : undefined}>
                      <td>
                        {a.title}
                        {a.description && <><br /><small className="muted">{a.description}</small></>}
                        {a.dismissed_reason && <><br /><small className="muted">Dismissed: {a.dismissed_reason}</small></>}
                        {(a.escalation_level ?? 0) > 0 && <><br /><Badge text="ESCALATED" tone="danger" /></>}
                      </td>
                      <td><SeverityBadge value={a.severity} /></td>
                      <td><StatusBadge value={lc === 'pending_verification' ? 'pending' : lc === 'dismissed' ? 'cancelled' : lc} /> <small>{LIFECYCLE_LABEL[lc]}</small></td>
                      <td><small>{a.department ?? '—'}</small></td>
                      <td><small>{new Date(a.created_at).toLocaleString()}</small></td>
                      <td className="table-actions">
                        {!closed && step && (
                          <button className="btn btn-sm" disabled={busyId === a.id}
                            onClick={() => step.to === 'action_required' || step.to === 'pending_verification'
                              ? setNoteFor({ alert: a, to: step.to })
                              : run(a.id, () => alertsApi.transition(a.id, step.to))}>{step.label}</button>
                        )}
                        {!closed && level && <button className="btn btn-sm" onClick={() => setAssignFor(a)}>Assign</button>}
                        {!closed && level === 'officer' && <button className="btn btn-sm" onClick={() => setDismissFor(a)}>Dismiss</button>}
                        <button className="btn btn-sm" onClick={() => setTimeline(a.id)}>Timeline</button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
          <div className="pager">
            <button className="btn btn-sm" disabled={page === 0} onClick={() => setPage(page - 1)}>← Prev</button>
            <span>Page {page + 1} · {data?.total ?? 0} total</span>
            <button className="btn btn-sm" disabled={(page + 1) * LIMIT >= (data?.total ?? 0)} onClick={() => setPage(page + 1)}>Next →</button>
          </div>
        </div>
      )}

      {timeline && <TimelineModal entityType="alert" entityId={timeline} onClose={() => setTimeline(null)} />}
      {dismissFor && <DismissModal alert={dismissFor} onClose={() => setDismissFor(null)}
        onDone={() => { setDismissFor(null); refetch() }} />}
      {assignFor && <AssignModal alert={assignFor} onClose={() => setAssignFor(null)}
        onDone={() => { setAssignFor(null); refetch() }} />}
      {noteFor && <NoteModal title={noteFor.to === 'action_required' ? 'Mark action required' : 'Submit for verification'}
        placeholder={noteFor.to === 'action_required' ? 'What must be done?' : 'What was done to correct it?'}
        onClose={() => setNoteFor(null)}
        onSubmit={async (note) => { await alertsApi.transition(noteFor.alert.id, noteFor.to, note); setNoteFor(null); refetch() }} />}
      <SimulatedDataNote />
    </div>
  )
}

function NoteModal({ title, placeholder, onSubmit, onClose }: {
  title: string; placeholder: string; onSubmit: (note: string) => Promise<void>; onClose: () => void
}) {
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  return (
    <Modal title={title} onClose={onClose}>
      <form className="form-grid" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setErr(null)
        try { await onSubmit(note) } catch (x) { setErr(x instanceof ApiError ? x.message : 'Failed') } finally { setBusy(false) }
      }}>
        <label>Note<textarea rows={3} value={note} placeholder={placeholder} onChange={(e) => setNote(e.target.value)} /></label>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Confirm'}</button>
      </form>
    </Modal>
  )
}

function DismissModal({ alert: a, onClose, onDone }: { alert: Alert; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  return (
    <Modal title="Dismiss as false positive" onClose={onClose}>
      <p className="muted">{a.title}</p>
      <form className="form-grid" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setErr(null)
        try { await alertsApi.dismiss(a.id, reason); onDone() } catch (x) { setErr(x instanceof ApiError ? x.message : 'Failed') } finally { setBusy(false) }
      }}>
        <label>Reason (required, audited)<textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy || reason.trim().length < 5}>{busy ? 'Saving…' : 'Dismiss alert'}</button>
      </form>
    </Modal>
  )
}

function AssignModal({ alert: a, onClose, onDone }: { alert: Alert; onClose: () => void; onDone: () => void }) {
  const [staff, setStaff] = useState<StaffMember[]>([])
  const [who, setWho] = useState(a.assigned_to_id ?? '')
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => { collabApi.staff(a.mine_id).then(setStaff).catch((x) => setErr(x instanceof ApiError ? x.message : 'Could not load staff')) }, [a.mine_id])
  return (
    <Modal title="Assign responsibility" onClose={onClose}>
      <form className="form-grid" onSubmit={async (e) => {
        e.preventDefault()
        try { await alertsApi.assign(a.id, who || null); onDone() } catch (x) { setErr(x instanceof ApiError ? x.message : 'Failed') }
      }}>
        <label>Responsible person
          <select value={who} onChange={(e) => setWho(e.target.value)}>
            <option value="">Unassigned (department queue)</option>
            {staff.map((s) => <option key={s.id} value={s.id}>{s.name} — {s.role.replace(/_/g, ' ')}</option>)}
          </select>
        </label>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary">Save</button>
      </form>
    </Modal>
  )
}
