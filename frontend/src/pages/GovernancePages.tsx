/**
 * Smart Governance & Compliance pages.
 *
 * One module, several exported pages, following existing page conventions
 * (useApiResource + ui components). All new pages are ADDITIVE: existing
 * pages (InspectionsPage, etc.) are untouched.
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { collabApi, governanceApi } from '../api/endpoints'
import type {
  AiCapability, AuditEvent, ComplianceSummary, Contractor, ContractorDocument, Emergency, GovernanceWorker,
  GovernanceTemplate, Geofence, RiskScore, SensorDevice,
  TelemetryReading,
} from '../api/endpoints'
import { useApiResource } from '../hooks/useApiResource'
import { ApiError } from '../api/client'
import {
  Badge, CertStatus, EmptyState, ErrorState, Modal, PageHeader, RiskLevelBadge,
  SeverityBadge, Skeleton, StatCard, StatusBadge, Tooltip,
} from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useMineSelection } from '../context/MineSelectionContext'
import { minesApi } from '../api/endpoints'
import type { InboxNotification, Mine } from '../api/types'
import MineMap from '../components/MineMap'

function statusTone(status: string): 'ok' | 'warn' | 'danger' | 'info' | 'muted' {
  switch (status) {
    case 'compliant': case 'normal': case 'valid': case 'LIVE': case 'synced': return 'ok'
    case 'attention': case 'warning': case 'expiring': case 'EXPERIMENTAL': case 'pending': return 'warn'
    case 'violation': case 'critical': case 'expired': case 'open': case 'failed': return 'danger'
    default: return 'muted'
  }
}

// ---------------------------------------------------------------------------
// Compliance dashboard (GREEN/AMBER/RED/GREY)
// ---------------------------------------------------------------------------

export function GovernanceCompliancePage() {
  const { data: summary, loading, error, refetch } = useApiResource(
    () => governanceApi.summary(undefined, 'monthly'), [])
  const { data: reqs } = useApiResource(() => governanceApi.requirements(), [])

  if (loading) return <div className="page"><PageHeader title="Compliance" /><Skeleton lines={4} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  const s = summary as ComplianceSummary | null
  return (
    <div className="page">
      <PageHeader
        title="Compliance Status"
        subtitle="Regulatory compliance position — monthly aggregation of assessed requirements and deadlines"
      />
      {s && (
        <>
          <div className="card ppe-summary" style={{
            borderLeftColor: s.violation > 0 ? 'var(--danger)' : s.attention > 0 ? 'var(--warn)' : s.compliant > 0 ? 'var(--ok)' : 'var(--border-strong)',
          }}>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: '.7rem', flexWrap: 'wrap' }}>
              <Badge
                text={s.violation > 0 ? 'NON-COMPLIANT — ACTION REQUIRED' : s.attention > 0 ? 'ATTENTION REQUIRED' : s.compliant > 0 ? 'COMPLIANT' : 'NOT ASSESSED'}
                tone={s.violation > 0 ? 'danger' : s.attention > 0 ? 'warn' : s.compliant > 0 ? 'ok' : 'muted'}
                dot large
              />
              <span className="muted">Overall score {s.score}% this period</span>
            </div>
          </div>
          <div className="stat-grid">
            <StatCard label="Score" value={`${s.score}%`} />
            <StatCard label="Compliant (GREEN)" value={s.compliant} tone="ok" />
            <StatCard label="Attention (AMBER)" value={s.attention} tone="warn" />
            <StatCard label="Violations (RED)" value={s.violation} tone="danger" flash={s.violation > 0} />
            <StatCard label="Not assessed (GREY)" value={s.not_assessed} tone="muted" />
            <StatCard label="Overdue actions" value={s.overdue_actions} tone="danger" flash={s.overdue_actions > 0} />
            <StatCard label="Due in 7 days" value={s.upcoming_deadlines} tone="warn" />
          </div>
        </>
      )}
      <div className="card">
        <h3>Configured requirements</h3>
        <p className="card-sub">Every requirement shows its configured source/reference. The system never claims a requirement is a legal one unless an administrator configured that source.</p>
        {(reqs ?? []).length === 0
          ? <EmptyState title="None configured" message="No compliance requirements configured yet. Administrators can add them from inspection templates." />
          : (
            <table className="table">
              <thead><tr><th>Title</th><th>Source / reference</th><th>Frequency</th></tr></thead>
              <tbody>
                {(reqs as GovernanceTemplate[]).map((r) => (
                  <tr key={r.id}>
                    <td className="table-link">{r.name}</td>
                    <td>{r.regulatory_reference ?? <span className="muted">not configured</span>}</td>
                    <td>{r.inspection_type}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
    </div>
  )
}



// ---------------------------------------------------------------------------
// Workers & contractors
// ---------------------------------------------------------------------------

export function WorkforcePage() {
  const { user } = useAuth()
  const { mineId, mines } = useMineSelection()
  const canEdit = !!user && ['mine_manager', 'safety_officer'].includes(user.role)
  const [tab, setTab] = useState<'workers' | 'attendance' | 'contractors'>('workers')
  const [notice, setNotice] = useState<string | null>(null)
  const [dialog, setDialog] = useState<null | 'worker' | 'shift' | 'contractor' | 'document'>(null)

  const workers = useApiResource(() => governanceApi.workers(mineId ?? undefined), [mineId])
  const shifts = useApiResource(() => governanceApi.shifts(mineId ?? undefined), [mineId])
  const attendance = useApiResource(() => governanceApi.attendance(mineId ?? undefined), [mineId])
  const contractors = useApiResource(() => governanceApi.contractors(), [])
  const docs = useApiResource(() => governanceApi.documents(), [])

  const refreshAll = () => { workers.refetch(); shifts.refetch(); attendance.refetch(); contractors.refetch(); docs.refetch() }
  const fail = (err: unknown, fallback: string) => alert(err instanceof ApiError ? err.message : fallback)

  if (workers.loading && !workers.data) return <div className="page"><PageHeader title="Workforce" /><Skeleton lines={4} /></div>
  if (workers.error) return <div className="page"><ErrorState message={workers.error} onRetry={workers.refetch} /></div>

  const workerList = workers.data ?? []
  const byId = new Map(workerList.map((w) => [w.id, w]))
  const mineName = (id: string) => mines.find((m: Mine) => m.id === id)?.name ?? id.slice(0, 8)
  const onSite = (attendance.data ?? []).filter((a) => a.check_in_at && !a.check_out_at)
  const onSiteIds = new Set(onSite.map((a) => a.worker_id))
  const docList = (docs.data ?? []) as ContractorDocument[]

  return (
    <div className="page">
      <PageHeader
        title="Workforce"
        subtitle="Workers, shifts and attendance, contractors and certificate verification"
        actions={
          <>
            <Badge text={`${onSite.length} ON SITE`} tone={onSite.length ? 'ok' : 'muted'} dot />
            {canEdit && tab === 'workers' && <button className="btn btn-primary" onClick={() => setDialog('worker')}>+ Add worker</button>}
            {canEdit && tab === 'attendance' && <button className="btn btn-primary" onClick={() => setDialog('shift')}>+ New shift</button>}
            {canEdit && tab === 'contractors' && (
              <>
                <button className="btn" onClick={() => setDialog('contractor')}>+ Contractor</button>
                <button className="btn btn-primary" onClick={() => setDialog('document')}>+ Certificate</button>
              </>
            )}
          </>
        }
      />
      {notice && <div className="card" role="status" style={{ padding: '.6rem 1rem' }}>{notice}</div>}
      <div className="filter-bar" role="tablist" aria-label="Workforce sections">
        {([['workers', `Workers (${workerList.length})`], ['attendance', 'Shifts & attendance'], ['contractors', 'Contractors & certificates']] as const).map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} className={`btn btn-sm${tab === k ? ' btn-primary' : ''}`} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>

      {tab === 'workers' && (
        <div className="card">
          {workerList.length === 0
            ? <EmptyState title="No workers" message={canEdit ? 'Add the first worker with "+ Add worker".' : 'No workers registered for your mines yet.'} />
            : (
              <table className="table">
                <thead><tr><th>Code</th><th>Name</th><th>Role</th><th>Mine</th><th>Phone</th><th>On site</th>{canEdit && <th />}</tr></thead>
                <tbody>
                  {workerList.map((w) => (
                    <tr key={w.id}>
                      <td><code>{w.employee_code}</code></td>
                      <td className="table-link">{w.full_name}</td>
                      <td>{w.role ?? '—'}</td>
                      <td><small>{mineName(w.mine_id)}</small></td>
                      <td><small>{w.phone ?? '—'}</small></td>
                      <td>{onSiteIds.has(w.id) ? <Badge text="ON SITE" tone="ok" dot /> : <Badge text="off site" tone="muted" />}</td>
                      {canEdit && (
                        <td className="table-actions">
                          {onSiteIds.has(w.id)
                            ? <button className="btn btn-sm" onClick={async () => {
                                const rec = onSite.find((a) => a.worker_id === w.id)
                                if (rec) try { await governanceApi.checkOut(rec.id); attendance.refetch() } catch (e) { fail(e, 'Check-out failed') }
                              }}>Check out</button>
                            : <button className="btn btn-sm" onClick={async () => {
                                try { await governanceApi.checkIn({ worker_id: w.id, mine_id: w.mine_id, verification: 'manual' }); attendance.refetch() } catch (e) { fail(e, 'Check-in failed') }
                              }}>Check in</button>}
                          <button className="btn btn-sm" onClick={async () => {
                            if (!window.confirm(`Deactivate ${w.full_name}? Their records are kept.`)) return
                            try { await governanceApi.updateWorker(w.id, { is_active: false }); refreshAll() } catch (e) { fail(e, 'Update failed') }
                          }}>Deactivate</button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
        </div>
      )}

      {tab === 'attendance' && (
        <>
          <div className="card">
            <h3>On site now ({onSite.length})</h3>
            {onSite.length === 0 ? <EmptyState title="Nobody checked in" message="Use Check in on the Workers tab." /> : (
              <table className="table">
                <thead><tr><th>Worker</th><th>Checked in</th><th>Method</th>{canEdit && <th />}</tr></thead>
                <tbody>
                  {onSite.map((a) => (
                    <tr key={a.id}>
                      <td>{byId.get(a.worker_id)?.full_name ?? a.worker_id.slice(0, 8)}</td>
                      <td><small>{a.check_in_at ? new Date(a.check_in_at).toLocaleString() : '—'}</small></td>
                      <td><small>{a.verification}</small></td>
                      {canEdit && <td className="table-actions"><button className="btn btn-sm" onClick={async () => {
                        try { await governanceApi.checkOut(a.id); attendance.refetch() } catch (e) { fail(e, 'Check-out failed') }
                      }}>Check out</button></td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="card">
            <h3>Shifts ({(shifts.data ?? []).length})</h3>
            {(shifts.data ?? []).length === 0 ? <EmptyState title="No shifts" message={canEdit ? 'Create one with "+ New shift".' : 'No shifts scheduled.'} /> : (
              <table className="table">
                <thead><tr><th>Shift</th><th>Mine</th><th>Starts</th><th>Ends</th></tr></thead>
                <tbody>
                  {(shifts.data ?? []).map((sh) => (
                    <tr key={sh.id}><td>{sh.name}</td><td><small>{mineName(sh.mine_id)}</small></td>
                      <td><small>{new Date(sh.starts_at).toLocaleString()}</small></td>
                      <td><small>{new Date(sh.ends_at).toLocaleString()}</small></td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="card">
            <h3>Attendance history</h3>
            {(attendance.data ?? []).length === 0 ? <EmptyState title="No attendance yet" message="Check-ins appear here." /> : (
              <table className="table">
                <thead><tr><th>Worker</th><th>In</th><th>Out</th></tr></thead>
                <tbody>
                  {(attendance.data ?? []).slice(0, 50).map((a) => (
                    <tr key={a.id}>
                      <td>{byId.get(a.worker_id)?.full_name ?? a.worker_id.slice(0, 8)}</td>
                      <td><small>{a.check_in_at ? new Date(a.check_in_at).toLocaleString() : '—'}</small></td>
                      <td><small>{a.check_out_at ? new Date(a.check_out_at).toLocaleString() : 'still on site'}</small></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

      {tab === 'contractors' && (
        <>
          <div className="card">
            <h3>Contractors ({(contractors.data ?? []).length})</h3>
            {(contractors.data ?? []).length === 0 ? <EmptyState title="No contractors" message={canEdit ? 'Add one with "+ Contractor".' : 'No contractors registered.'} /> : (
              <table className="table">
                <thead><tr><th>Name</th><th>Contact</th><th>Phone</th><th>Email</th></tr></thead>
                <tbody>
                  {(contractors.data ?? []).map((c) => (
                    <tr key={c.id}><td className="table-link">{c.name}</td><td>{c.contact_person ?? '—'}</td><td>{c.phone ?? '—'}</td><td>{c.email ?? '—'}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="card">
            <h3>Certificates &amp; documents ({docList.length})</h3>
            <p className="card-sub">Verification status is what an authorised person recorded — the system does not claim cryptographic authenticity of scans.</p>
            {docList.length === 0 ? <EmptyState title="No documents" message={canEdit ? 'Add one with "+ Certificate".' : 'No documents on file.'} /> : (
              <table className="table">
                <thead><tr><th>Title</th><th>Type</th><th>Holder</th><th>Expires</th><th>Certificate status</th><th>Recorded status</th>{canEdit && <th>Verify</th>}</tr></thead>
                <tbody>
                  {docList.map((d) => (
                    <tr key={d.id}>
                      <td className="table-link">{d.title}</td>
                      <td>{d.doc_type.replace(/_/g, ' ')}</td>
                      <td><small>{d.worker_id ? byId.get(d.worker_id)?.full_name ?? 'worker' : (contractors.data ?? []).find((c) => c.id === d.contractor_id)?.name ?? '—'}</small></td>
                      <td><small>{d.expires_on?.slice(0, 10) ?? '—'}</small></td>
                      <td><CertStatus expiresOn={d.expires_on} verificationStatus={d.verification_status} /></td>
                      <td><Badge text={d.verification_status.replace(/_/g, ' ')} tone={statusTone(d.verification_status)} /></td>
                      {canEdit && (
                        <td className="table-actions">
                          <button className="btn btn-sm" onClick={async () => { try { await governanceApi.verifyDocument(d.id, 'valid'); docs.refetch() } catch (e) { fail(e, 'Verification failed') } }}>Valid</button>
                          <button className="btn btn-sm" onClick={async () => { try { await governanceApi.verifyDocument(d.id, 'rejected'); docs.refetch() } catch (e) { fail(e, 'Verification failed') } }}>Reject</button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

      {dialog === 'worker' && <WorkerDialog mines={mines} defaultMine={mineId} contractors={contractors.data ?? []}
        onClose={() => setDialog(null)} onDone={() => { setDialog(null); setNotice('Worker added.'); refreshAll() }} />}
      {dialog === 'shift' && <ShiftDialog mines={mines} defaultMine={mineId}
        onClose={() => setDialog(null)} onDone={() => { setDialog(null); setNotice('Shift created.'); refreshAll() }} />}
      {dialog === 'contractor' && <ContractorDialog
        onClose={() => setDialog(null)} onDone={() => { setDialog(null); setNotice('Contractor added.'); refreshAll() }} />}
      {dialog === 'document' && <DocumentDialog workers={workerList} contractors={contractors.data ?? []}
        onClose={() => setDialog(null)} onDone={() => { setDialog(null); setNotice('Certificate recorded — awaiting verification.'); refreshAll() }} />}
    </div>
  )
}

function useSubmit(onDone: () => void) {
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null)
    try { await fn(); onDone() } catch (e) { setErr(e instanceof ApiError ? e.message : 'Request failed') } finally { setBusy(false) }
  }
  return { err, busy, run }
}

function WorkerDialog({ mines, defaultMine, contractors, onClose, onDone }: {
  mines: Mine[]; defaultMine: string | null; contractors: Contractor[]; onClose: () => void; onDone: () => void
}) {
  const [f, setF] = useState({ mine_id: defaultMine ?? mines[0]?.id ?? '', employee_code: '', full_name: '', role: '', phone: '', contractor_id: '' })
  const { err, busy, run } = useSubmit(onDone)
  return (
    <Modal title="Add worker" onClose={onClose}>
      <form className="form-grid" onSubmit={(e) => {
        e.preventDefault()
        if (!f.mine_id || !f.employee_code.trim() || !f.full_name.trim()) return
        run(() => governanceApi.createWorker({ ...f, contractor_id: f.contractor_id || null, role: f.role || null, phone: f.phone || null }))
      }}>
        <label>Mine<select value={f.mine_id} onChange={(e) => setF({ ...f, mine_id: e.target.value })}>
          {mines.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
        <div className="form-row">
          <label>Employee code<input value={f.employee_code} onChange={(e) => setF({ ...f, employee_code: e.target.value })} placeholder="EMP-001" /></label>
          <label>Full name<input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></label>
        </div>
        <div className="form-row">
          <label>Role / trade<input value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })} placeholder="Driller, Blaster…" /></label>
          <label>Phone<input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></label>
        </div>
        <label>Contractor (if not a direct employee)<select value={f.contractor_id} onChange={(e) => setF({ ...f, contractor_id: e.target.value })}>
          <option value="">Direct employee</option>{contractors.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Add worker'}</button>
      </form>
    </Modal>
  )
}

function ShiftDialog({ mines, defaultMine, onClose, onDone }: {
  mines: Mine[]; defaultMine: string | null; onClose: () => void; onDone: () => void
}) {
  const [f, setF] = useState({ mine_id: defaultMine ?? mines[0]?.id ?? '', name: 'Morning', starts_at: '', ends_at: '' })
  const { err, busy, run } = useSubmit(onDone)
  return (
    <Modal title="New shift" onClose={onClose}>
      <form className="form-grid" onSubmit={(e) => {
        e.preventDefault()
        if (!f.mine_id || !f.starts_at || !f.ends_at) return
        run(() => governanceApi.createShift({ ...f, starts_at: new Date(f.starts_at).toISOString(), ends_at: new Date(f.ends_at).toISOString() }))
      }}>
        <label>Mine<select value={f.mine_id} onChange={(e) => setF({ ...f, mine_id: e.target.value })}>
          {mines.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></label>
        <label>Shift name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <div className="form-row">
          <label>Starts<input type="datetime-local" value={f.starts_at} onChange={(e) => setF({ ...f, starts_at: e.target.value })} /></label>
          <label>Ends<input type="datetime-local" value={f.ends_at} onChange={(e) => setF({ ...f, ends_at: e.target.value })} /></label>
        </div>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Create shift'}</button>
      </form>
    </Modal>
  )
}

function ContractorDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ name: '', contact_person: '', phone: '', email: '' })
  const { err, busy, run } = useSubmit(onDone)
  return (
    <Modal title="Add contractor" onClose={onClose}>
      <form className="form-grid" onSubmit={(e) => {
        e.preventDefault()
        if (!f.name.trim()) return
        run(() => governanceApi.createContractor({ name: f.name, contact_person: f.contact_person || null, phone: f.phone || null, email: f.email || null }))
      }}>
        <label>Company name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label>Contact person<input value={f.contact_person} onChange={(e) => setF({ ...f, contact_person: e.target.value })} /></label>
        <div className="form-row">
          <label>Phone<input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} /></label>
          <label>Email<input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
        </div>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Add contractor'}</button>
      </form>
    </Modal>
  )
}

const DOC_TYPES = ['safety_certificate', 'medical_fitness', 'training_record', 'license', 'insurance', 'other']

function DocumentDialog({ workers, contractors, onClose, onDone }: {
  workers: GovernanceWorker[]; contractors: Contractor[]; onClose: () => void; onDone: () => void
}) {
  const [f, setF] = useState({ holder: 'worker', worker_id: workers[0]?.id ?? '', contractor_id: contractors[0]?.id ?? '',
    doc_type: 'safety_certificate', title: '', document_ref: '', issued_on: '', expires_on: '' })
  const { err, busy, run } = useSubmit(onDone)
  return (
    <Modal title="Record certificate / document" onClose={onClose}>
      <form className="form-grid" onSubmit={(e) => {
        e.preventDefault()
        if (!f.title.trim() || !f.document_ref.trim()) return
        run(() => governanceApi.createDocument({
          worker_id: f.holder === 'worker' ? f.worker_id || null : null,
          contractor_id: f.holder === 'contractor' ? f.contractor_id || null : null,
          doc_type: f.doc_type, title: f.title, document_ref: f.document_ref,
          issued_on: f.issued_on ? new Date(f.issued_on).toISOString() : null,
          expires_on: f.expires_on ? new Date(f.expires_on).toISOString() : null,
        }))
      }}>
        <div className="form-row">
          <label>Belongs to<select value={f.holder} onChange={(e) => setF({ ...f, holder: e.target.value })}>
            <option value="worker">A worker</option><option value="contractor">A contractor</option></select></label>
          {f.holder === 'worker'
            ? <label>Worker<select value={f.worker_id} onChange={(e) => setF({ ...f, worker_id: e.target.value })}>
                {workers.map((w) => <option key={w.id} value={w.id}>{w.full_name} ({w.employee_code})</option>)}</select></label>
            : <label>Contractor<select value={f.contractor_id} onChange={(e) => setF({ ...f, contractor_id: e.target.value })}>
                {contractors.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>}
        </div>
        <div className="form-row">
          <label>Type<select value={f.doc_type} onChange={(e) => setF({ ...f, doc_type: e.target.value })}>
            {DOC_TYPES.map((t) => <option key={t} value={t}>{t.replace(/_/g, ' ')}</option>)}</select></label>
          <label>Title<input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="Blasting licence" /></label>
        </div>
        <label>Document reference / number<input value={f.document_ref} onChange={(e) => setF({ ...f, document_ref: e.target.value })} /></label>
        <div className="form-row">
          <label>Issued<input type="date" value={f.issued_on} onChange={(e) => setF({ ...f, issued_on: e.target.value })} /></label>
          <label>Expires<input type="date" value={f.expires_on} onChange={(e) => setF({ ...f, expires_on: e.target.value })} /></label>
        </div>
        {err && <div className="form-error" role="alert">{err}</div>}
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving…' : 'Record certificate'}</button>
      </form>
    </Modal>
  )
}

// ---------------------------------------------------------------------------
// Emergency
// ---------------------------------------------------------------------------

const EMERGENCY_TYPES = ['fire', 'gas_leak', 'collapse', 'ppe_critical', 'worker_emergency', 'other']

export function EmergencyPage() {
  const { data, loading, error, refetch } = useApiResource(() => governanceApi.emergencies(), [])
  const mines = useApiResource(() => minesApi.list({ limit: 200 }).then((r) => r.items), [])
  const [title, setTitle] = useState('')
  const [type, setType] = useState('fire')
  const [severity, setSeverity] = useState('critical')
  const [mineId, setMineId] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (loading) return <div className="page"><PageHeader title="Emergency" /><Skeleton lines={3} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  async function create(e: React.FormEvent) {
    e.preventDefault()
    setFormError(null)
    if (!title || !mineId) { setFormError('Mine and title are required.'); return }
    setBusy(true)
    try {
      await governanceApi.createEmergency({ mine_id: mineId, emergency_type: type, severity, title })
      setTitle('')
      refetch()
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Could not create emergency.')
    } finally { setBusy(false) }
  }

  async function resolve(id: string) {
    try { await governanceApi.updateEmergency(id, { status: 'resolved' }); refetch() } catch { /* listed error path */ }
  }

  const list = (data as Emergency[] | undefined) ?? []
  const open = list.filter((em) => em.status === 'open')
  const resolved = list.filter((em) => em.status !== 'open')

  return (
    <div className="page">
      <PageHeader
        title="Emergency"
        subtitle="Declare and manage emergency events. Declaring an emergency immediately notifies responsible personnel."
        actions={<Badge text={`${open.length} OPEN`} tone={open.length ? 'danger' : 'ok'} dot />}
      />
      <form onSubmit={create} className="card">
        <h3>Declare an emergency</h3>
        <div className="form-row">
          <label>Mine <span className="req" />
            <select value={mineId} onChange={(e) => setMineId(e.target.value)}>
              <option value="">Select mine…</option>
              {((mines.data ?? []) as Mine[]).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
            </select>
          </label>
          <label>Type
            <select value={type} onChange={(e) => setType(e.target.value)}>
              {EMERGENCY_TYPES.map((t) => <option key={t} value={t}>{t.replace(/_/g, ' ')}</option>)}
            </select>
          </label>
          <label>Severity
            <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
              {['low', 'medium', 'high', 'critical'].map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>Title <span className="req" />
            <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Short, factual description" />
          </label>
        </div>
        {formError && <div className="form-error" role="alert" style={{ marginTop: 8 }}>{formError}</div>}
        <div style={{ marginTop: 10 }}>
          <button className="btn btn-danger" disabled={busy}>🚨 Declare emergency</button>
        </div>
      </form>
      {list.length === 0
        ? <EmptyState title="No emergencies" message="No emergency events have been declared. This page will show declared events with their status."
        />
        : (
          <>
            {open.length > 0 && (
              <div className="card">
                <h3>Open emergencies ({open.length})</h3>
                <table className="table">
                  <thead><tr><th>When</th><th>Type</th><th>Title</th><th>Severity</th><th>Status</th><th></th></tr></thead>
                  <tbody>
                    {open.map((em) => (
                      <tr key={em.id} className="row-critical">
                        <td><small>{new Date(em.created_at).toLocaleString()}</small></td>
                        <td>{em.emergency_type}</td>
                        <td className="table-link">{em.title}</td>
                        <td><SeverityBadge value={em.severity} /></td>
                        <td><StatusBadge value={em.status} /></td>
                        <td><button className="btn btn-sm btn-success" onClick={() => resolve(em.id)}>Mark resolved</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {resolved.length > 0 && (
              <div className="card">
                <h3>Resolved ({resolved.length})</h3>
                <table className="table">
                  <thead><tr><th>When</th><th>Type</th><th>Title</th><th>Severity</th><th>Status</th></tr></thead>
                  <tbody>
                    {resolved.map((em) => (
                      <tr key={em.id}>
                        <td><small>{new Date(em.created_at).toLocaleString()}</small></td>
                        <td>{em.emergency_type}</td>
                        <td>{em.title}</td>
                        <td><SeverityBadge value={em.severity} /></td>
                        <td><StatusBadge value={em.status} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Telemetry (clearly labeled DEMO devices)
// ---------------------------------------------------------------------------

export function TelemetryPage() {
  const { data: devices, loading, error, refetch } = useApiResource(() => governanceApi.devices(), [])
  const { data: readings } = useApiResource(() => governanceApi.readings({ limit: 50 }), [])

  if (loading) return <div className="page"><PageHeader title="Telemetry" /><Skeleton lines={4} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  return (
    <div className="page">
      <PageHeader
        title="Telemetry"
        subtitle="Environmental sensor readings with configured warning/critical thresholds"
        actions={<Badge text="DEMO SENSORS ONLY" tone="warn" />}
      />
      <UnavailTelemetryIntro />
      <div className="card">
        <h3>Sensor devices ({(devices as SensorDevice[] | undefined ?? []).length})</h3>
        {(devices as SensorDevice[] | undefined ?? []).length === 0
          ? <EmptyState title="No sensors" message="No sensor devices registered. Real sensors integrate via the same API; demo devices are labeled DEMO." />
          : (
            <table className="table">
              <thead><tr><th>Device</th><th>Parameter</th><th>Source</th><th>Warning at</th><th>Critical at</th><th>Last seen</th></tr></thead>
              <tbody>
                {(devices as SensorDevice[]).map((d) => (
                  <tr key={d.id}>
                    <td><code>{d.device_code}</code></td>
                    <td>{d.parameter} ({d.unit})</td>
                    <td>{d.source === 'demo'
                      ? <Tooltip text="This device is simulated for demonstration — its readings are generated data, never real measurements."><Badge text="DEMO" tone="warn" /></Tooltip>
                      : <Badge text="REAL" tone="ok" />}</td>
                    <td className="num">{d.warning_threshold ?? '—'}</td>
                    <td className="num">{d.critical_threshold ?? '—'}</td>
                    <td><small>{d.last_seen_at ? new Date(d.last_seen_at).toLocaleString() : 'never'}</small></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
      <div className="card">
        <h3>Recent readings</h3>
        {(readings as TelemetryReading[] | undefined ?? []).length === 0
          ? <EmptyState title="No readings" message="No telemetry readings recorded yet." />
          : (
            <table className="table">
              <thead><tr><th>When</th><th>Device</th><th>Value</th><th>Status</th></tr></thead>
              <tbody>
                {(readings as TelemetryReading[]).map((r) => (
                  <tr key={r.id} className={r.status === 'critical' ? 'row-critical' : undefined}>
                    <td><small>{new Date(r.recorded_at).toLocaleString()}</small></td>
                    <td><small><code>{r.device_id.slice(0, 8)}…</code></small></td>
                    <td className="num">{r.value} {r.unit}</td>
                    <td><Badge text={r.status} tone={statusTone(r.status)} dot /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
    </div>
  )
}

function UnavailTelemetryIntro() {
  return null
}

// ---------------------------------------------------------------------------
// Risk (explainable)
// ---------------------------------------------------------------------------

export function GovernanceRiskPage() {
  const { data, loading, error, refetch } = useApiResource(() => governanceApi.riskAll(), [])
  if (loading) return <div className="page"><PageHeader title="Risk Score" /><Skeleton lines={3} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  return (
    <div className="page">
      <PageHeader
        title="Risk Score"
        subtitle="Deterministic weighted score — every contribution is shown. No opaque AI; no hidden inputs."
      />
      <div className="stat-grid">
        {(['low', 'medium', 'high', 'critical'] as const).map((bandUppercase) => {
          const bandLower = bandUppercase
          const n = ((data as RiskScore[] | undefined) ?? []).filter((r) => r.band === bandLower).length
          return <StatCard key={bandLower} label={`${bandLower.toUpperCase()} risk`} value={n}
            tone={bandLower === 'low' ? 'ok' : bandLower === 'medium' ? 'warn' : 'danger'} />
        })}
      </div>
      {((data as RiskScore[] | undefined) ?? []).length === 0
        ? <EmptyState title="No scores" message="No mines to score yet. Risk appears once system data is available."
        />
        : (data as RiskScore[]).map((r) => (
          <div key={r.mine_id} className="card">
            <div className="risk-head">
              <div>
                <h3 style={{ textTransform: 'none', letterSpacing: 0, color: 'var(--text)', fontSize: '.95rem' }}>Mine {r.mine_id.slice(0, 8)}…</h3>
                <RiskLevelBadge level={r.band} />
              </div>
              <div className="risk-score">
                <div className="risk-score-number">{r.score}<small>/100</small></div>
                <div className={`risk-bar level-${r.band.toLowerCase()}`}><div style={{ width: `${Math.min(100, r.score)}%` }} /></div>
              </div>
            </div>
            {r.factors.length === 0
              ? <div className="muted" style={{ marginTop: 8 }}>No contributing risk factors — nothing counts against this mine.</div>
              : (
                <div style={{ marginTop: 10 }}>
                  {r.factors.map((f, i) => (
                    <div key={i} className="risk-factor-row">
                      <span className="risk-factor-pts">+{f.points}</span>
                      <div>
                        <strong style={{ fontSize: '.84rem' }}>{f.factor.replace(/_/g, ' ')}</strong>
                        <div className="muted small">{f.detail}</div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
          </div>
        ))}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Audit log (admin; tamper-evident — hash chain, NOT blockchain)
// ---------------------------------------------------------------------------

export function AuditLogPage() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const { data, loading, error, refetch } = useApiResource(
    () => (isAdmin ? governanceApi.audit({ limit: 200 }) : Promise.resolve([])), [isAdmin])
  const { data: verify } = useApiResource(
    () => (isAdmin ? governanceApi.auditVerify() : Promise.resolve(null)), [isAdmin])
  const [query, setQuery] = useState('')
  const [roleFilter, setRoleFilter] = useState('')

  if (!isAdmin) {
    return <div className="page"><PageHeader title="Audit Log" /><div className="card"><p className="muted">Audit log is restricted to administrators.</p></div></div>
  }
  if (loading) return <div className="page"><PageHeader title="Audit Log" /><Skeleton lines={4} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  const allEntries = (data as AuditEvent[] | undefined) ?? []
  const actorRoles = [...new Set(allEntries.map((e) => e.actor_role).filter(Boolean))] as string[]
  const needle = query.trim().toLowerCase()
  const entries = allEntries.filter((e) => {
    if (roleFilter && e.actor_role !== roleFilter) return false
    if (!needle) return true
    return [e.action, e.entity_type, e.entity_id ?? '', e.actor_role ?? '', e.mine_id ?? ''].some(
      (field) => field.toLowerCase().includes(needle),
    )
  })

  return (
    <div className="page">
      <PageHeader
        title="Audit Log"
        subtitle="Tamper-evident SHA-256 hash chain. Detection of any modification to past entries."
        actions={verify && (
          <Badge
            text={verify.valid ? `CHAIN VERIFIED — ${verify.entries} ENTRIES` : `CHAIN TAMPERED — SEQ ${(verify as { broken_at_seq?: number }).broken_at_seq}`}
            tone={verify.valid ? 'ok' : 'danger'} dot large
          />
        )}
      />
      <div className="card">
        <p className="card-sub">
          Each entry's hash includes the previous entry's hash. Changing any past record breaks
          every later hash, which the verification badge detects. (A hash chain — not a blockchain.)
        </p>
        <div className="filter-bar" style={{ marginBottom: '.7rem' }}>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search action, resource, actor or mine ID"
            aria-label="Search audit entries"
            style={{ minWidth: 260 }}
          />
          <select value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)} aria-label="Filter by actor role">
            <option value="">All actor roles</option>
            {actorRoles.map((role) => <option key={role} value={role}>{role}</option>)}
          </select>
          <span className="muted">{entries.length} of {allEntries.length} entries</span>
        </div>
        {entries.length === 0
          ? <EmptyState title="No events" message="No audit events recorded yet. Actions such as inspections, evidence uploads and approvals append to the chain."
          />
          : (
            <table className="table">
              <thead><tr><th>#</th><th>When</th><th>Actor</th><th>Action</th><th>Entity</th><th>Hash</th></tr></thead>
              <tbody>
                {entries.map((e) => (
                  <tr key={e.id}>
                    <td className="num muted">{e.seq}</td>
                    <td><small>{new Date(e.created_at).toLocaleString()}</small></td>
                    <td>{e.actor_role ?? '—'}</td>
                    <td><code style={{ fontSize: '.78em' }}>{e.action}</code></td>
                    <td><small>{e.entity_type}{e.entity_id ? ` ${e.entity_id.slice(0, 8)}…` : ''}</small></td>
                    <td className="muted monospace">{e.event_hash.slice(0, 12)}…</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Notifications
// ---------------------------------------------------------------------------

export function NotificationsPage() {
  const navigate = useNavigate()
  const { data, loading, error, refetch } = useApiResource(() => collabApi.notifications(), [])
  const [busy, setBusy] = useState(false)

  if (loading) return <div className="page"><PageHeader title="Notifications" /><Skeleton lines={3} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  const list = data ?? []
  const unreadCount = list.filter((n) => !n.read_at).length

  async function markAllRead() {
    setBusy(true)
    try { await collabApi.markAllRead(); refetch() } finally { setBusy(false) }
  }
  async function open(n: InboxNotification) {
    if (!n.read_at) { try { await collabApi.markRead([n.id]) } catch { /* ignore */ } }
    if (n.link) navigate(n.link); else refetch()
  }

  const CATEGORY_TONE: Record<string, 'ok' | 'warn' | 'danger' | 'info' | 'muted'> = {
    emergency: 'danger', escalation: 'danger', overdue_action: 'danger', alert: 'warn', incident: 'warn',
    corrective_action: 'info', verification: 'info', inspection: 'info', ppe: 'danger', compliance: 'warn', system: 'muted',
  }
  const CAT_LABEL: Record<string, string> = {
    emergency: 'Emergency', escalation: 'Escalated', overdue_action: 'Overdue action', alert: 'Alert',
    incident: 'Incident', corrective_action: 'Corrective action', verification: 'Verification',
    inspection: 'Inspection', ppe: 'PPE violation', compliance: 'Compliance', system: 'System',
  }

  return (
    <div className="page">
      <PageHeader
        title="Notifications"
        subtitle="Work routed to you by responsibility and mine assignment — click an item to open the record"
        actions={
          <>
            <Badge text={unreadCount ? `${unreadCount} UNREAD` : 'ALL READ'} tone={unreadCount ? 'danger' : 'ok'} dot />
            <button className="btn" disabled={busy || unreadCount === 0} onClick={markAllRead}>Mark all read</button>
          </>
        }
      />
      {list.length === 0
        ? <EmptyState title="Inbox empty" message="Nothing needs your attention. You will be notified here about alerts, incidents, assigned actions, inspections, verification requests and escalations." />
        : (
          <div>
            {list.map((n) => (
              <div key={n.id} className={`card${!n.read_at ? ' card-danger' : ''}`}
                style={{ padding: '.8rem 1rem', marginBottom: 8, opacity: n.read_at ? 0.72 : 1, cursor: n.link ? 'pointer' : 'default' }}
                onClick={() => open(n)} role="button" tabIndex={0}
                onKeyDown={(e) => { if (e.key === 'Enter') open(n) }}>
                <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
                  <Badge text={CAT_LABEL[n.category] ?? n.category} tone={CATEGORY_TONE[n.category] ?? 'muted'} dot={!n.read_at} />
                  <strong>{n.title}</strong>
                  <span className="muted" style={{ fontSize: 12, marginLeft: 'auto' }}>{new Date(n.created_at).toLocaleString()}</span>
                </div>
                {n.body && <div className="muted" style={{ marginTop: 4, fontSize: '.84rem' }}>{n.body}</div>}
                {n.link && <div style={{ marginTop: 4, fontSize: '.8rem' }}>Open record →</div>}
              </div>
            ))}
          </div>
        )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// AI workbench (honest capability matrix)
// ---------------------------------------------------------------------------

export function AiWorkbenchPage() {
  const { data, loading, error, refetch } = useApiResource(() => governanceApi.aiCapabilities(), [])
  if (loading) return <div className="page"><PageHeader title="AI Workbench" /><Skeleton lines={3} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  const labels: Record<string, string> = {
    ppe_detection: 'PPE Detection (Vyra)',
    inspection_photo_analysis: 'Inspection Photo Analysis',
    ocr: 'OCR — Document Digitization',
    voice_transcription: 'Voice Transcription',
    translation: 'Translation',
    risk_analysis: 'Risk Analysis (deterministic)',
  }
  const capTone = (status: string): 'ok' | 'warn' | 'danger' | 'info' | 'muted' =>
    status === 'LIVE' ? 'ok' : status === 'EXPERIMENTAL' || status === 'DEMO' ? 'warn' : 'muted'

  return (
    <div className="page">
      <PageHeader
        title="AI Workbench"
        subtitle="Capability matrix with honest status labels. The system never claims a capability is available when it is not."
      />
      <div className="card">
        <p className="card-sub">Status meanings — <Badge text="LIVE" tone="ok" dot /> production-ready and in use · <Badge text="EXPERIMENTAL / DEMO" tone="warn" dot /> working but restricted or simulated · <Badge text="UNAVAILABLE" tone="muted" dot /> not configured, no false output is produced.</p>
        <table className="table">
          <thead><tr><th>Capability</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>
            {Object.entries((data as Record<string, AiCapability>) ?? {}).map(([key, cap]) => (
              <tr key={key}>
                <td className="table-link">{labels[key] ?? key}</td>
                <td><Badge text={cap.status} tone={capTone(cap.status)} dot /></td>
                <td className="muted">{cap.note ?? cap.provider ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Geofencing
// ---------------------------------------------------------------------------

export function GeofencePage() {
  const { data, loading, error, refetch } = useApiResource(() => governanceApi.geofences(), [])
  const mines = useApiResource(() => minesApi.list({ limit: 200 }).then((r) => r.items), [])
  const [lat, setLat] = useState<string>('')
  const [lng, setLng] = useState<string>('')
  const [mineId, setMineId] = useState('')
  const [result, setResult] = useState<{ status: string; message?: string; unver: boolean } | null>(null)

  if (loading) return <div className="page"><PageHeader title="Geofencing" /><Skeleton lines={3} /></div>
  if (error) return <div className="page"><ErrorState message={error} onRetry={refetch} /></div>

  function check() {
    setResult(null)
    const latNum = lat === '' ? undefined : Number(lat)
    const lngNum = lng === '' ? undefined : Number(lng)
    const unver = lat === '' || lng === ''
    governanceApi.verifyLocation(mineId, latNum, lngNum)
      .then((r) => setResult({ ...r, unver }))
      .catch((err) => setResult({ status: 'ERROR', message: err instanceof ApiError ? err.message : 'Verification failed', unver: true }))
  }

  const gfList = (data as Geofence[] | undefined) ?? []
  return (
    <div className="page">
      <PageHeader
        title="Geofencing"
        subtitle="Mine boundaries with server-side location verification. No GPS data is ever fabricated — devices without coordinates report that honestly."
      />
      <div className="card">
        <h3>Mine boundaries</h3>
        {gfList.length === 0
          ? <EmptyState title="No geofences" message="No mine boundaries configured yet. Geofences define radius or polygon boundaries used for zone safety rules."
          />
          : (
            <>
              <MineMap
                points={gfList
                  .filter((g) => g.boundary_type === 'radius' && g.center_lat != null && g.center_lng != null)
                  .map((g) => ({ id: g.id, label: g.name, latitude: g.center_lat as number, longitude: g.center_lng as number, kind: 'geofence' as const }))}
                height={280}
              />
              <table className="table" style={{ marginTop: 12 }}>
                <thead><tr><th>Name</th><th>Mine</th><th>Type</th><th>Center / polygon</th><th>Radius</th></tr></thead>
                <tbody>
                  {gfList.map((g) => (
                    <tr key={g.id}>
                      <td className="table-link">{g.name}</td>
                      <td><small>{(((mines.data ?? []) as Mine[]).find((m) => m.id === g.mine_id)?.name) ?? g.mine_id.slice(0, 8) + '…'}</small></td>
                      <td>{g.boundary_type}</td>
                      <td><small>{g.boundary_type === 'radius' ? `${g.center_lat}, ${g.center_lng}` : `${g.polygon_json?.length ?? 0} points`}</small></td>
                      <td className="num">{g.radius_m ? `${g.radius_m} m` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
      </div>
      <div className="card">
        <h3>Verify a location</h3>
        <p className="card-sub">Leave coordinates blank to see how the system reports an honest UNAVAILABLE result (as devices without GPS do).</p>
        <div className="form-row">
          <label>Mine
            <select value={mineId} onChange={(e) => setMineId(e.target.value)}>
              <option value="">Select mine…</option>
              {((mines.data ?? []) as Mine[]).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
            </select>
          </label>
          <label>Latitude
            <input value={lat} onChange={(e) => setLat(e.target.value)} placeholder="blank = unavailable" inputMode="decimal" />
          </label>
          <label>Longitude
            <input value={lng} onChange={(e) => setLng(e.target.value)} placeholder="blank = unavailable" inputMode="decimal" />
          </label>
        </div>
        <div style={{ marginTop: 10 }}>
          <button className="btn btn-primary" onClick={check} disabled={!mineId}>Verify</button>
        </div>
        {result && (
          <div style={{ marginTop: 10 }}>
            <Badge
              text={result.status.toUpperCase()}
              tone={result.status === 'inside' ? 'ok' : result.status === 'outside' ? 'danger' : 'muted'}
              dot large
            />
            {result.message && <span className="muted" style={{ marginLeft: 8 }}>{result.message}</span>}
          </div>
        )}
      </div>
    </div>
  )
}
