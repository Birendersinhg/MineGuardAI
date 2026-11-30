import { collabApi } from '../api/endpoints'
import { useApiResource } from '../hooks/useApiResource'
import { ErrorState, Loading, Modal } from './ui'

const LABELS: Record<string, string> = {
  'alert.create': 'Detected / raised', 'alert.recorded': 'Recorded', 'alert.acknowledged': 'Acknowledged',
  'alert.investigating': 'Investigation started', 'alert.action_required': 'Corrective action required',
  'alert.pending_verification': 'Submitted for verification', 'alert.resolved': 'Verified and resolved',
  'alert.dismissed': 'Dismissed as false positive', 'alert.assign': 'Responsibility assigned',
  'alert.escalated': 'Escalated (unacknowledged)',
  'incident.create': 'Reported', 'incident.recorded': 'Recorded', 'incident.investigating': 'Investigation started',
  'incident.action_required': 'Corrective action required', 'incident.resolved': 'Resolved (pending closure)',
  'incident.closed': 'Closed', 'incident.open': 'Reopened', 'incident.assign': 'Responsibility assigned',
  'incident.note': 'Investigation note',
  'action.create': 'Action assigned', 'action.recorded': 'Recorded', 'action.update': 'Updated',
  'action.submitted': 'Submitted for verification', 'action.verified': 'Verified and completed',
  'action.rejected': 'Rework requested', 'action.overdue': 'Became overdue',
  'inspection.create': 'Inspection scheduled', 'inspection.update': 'Inspection updated',
  'inspection.submit': 'Inspection submitted',
}

export function label(action: string): string {
  return LABELS[action] ?? action.replace(/[._]/g, ' ')
}

/** Shared activity timeline for one record (from the tamper-evident audit chain). */
export function TimelineModal({ entityType, entityId, onClose }: {
  entityType: 'alert' | 'incident' | 'corrective_action' | 'inspection'
  entityId: string
  onClose: () => void
}) {
  const { data, loading, error, refetch } = useApiResource(() => collabApi.timeline(entityType, entityId), [entityType, entityId])
  return (
    <Modal title="Activity timeline" onClose={onClose}>
      {loading ? <Loading /> : error ? <ErrorState message={error} onRetry={refetch} /> : (
        <ol className="timeline" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {(data?.events ?? []).map((e) => (
            <li key={`${e.seq}-${e.at}`} style={{ padding: '.5rem 0', borderBottom: '1px solid var(--border, #e5e7eb)' }}>
              <strong>{label(e.action)}</strong>
              <div className="muted" style={{ fontSize: 12 }}>
                {new Date(e.at).toLocaleString()}
                {' · '}{e.actor_name ?? (e.actor_role === 'system' || !e.actor_role ? 'System' : e.actor_role.replace(/_/g, ' '))}
                {e.actor_name && e.actor_role ? ` (${e.actor_role.replace(/_/g, ' ')})` : ''}
              </div>
              {Object.entries(e.detail).filter(([k]) => !['from', 'to'].includes(k) || true).map(([k, v]) => (
                <div key={k} style={{ fontSize: 12 }}>
                  <span className="muted">{k.replace(/_/g, ' ')}:</span> {typeof v === 'object' ? JSON.stringify(v) : String(v)}
                </div>
              ))}
            </li>
          ))}
        </ol>
      )}
    </Modal>
  )
}
