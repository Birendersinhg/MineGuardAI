/** TypeScript mirrors of the backend Pydantic schemas. */

export interface Paginated<T> {
  items: T[]
  total: number
  skip: number
  limit: number
}

export type Role = 'admin' | 'mine_manager' | 'safety_officer' | 'environmental_officer' | 'government_officer'

/** Directory totals per role, used by the Users page tabs. */
export interface RoleCounts {
  total: number
  by_role: Partial<Record<Role, number>>
  active: number
  inactive: number
}
export type Severity = 'low' | 'medium' | 'high' | 'critical'

export interface User {
  id: string
  email: string
  full_name: string
  role: Role
  /** Verified mobile (digits incl. country code); present after OTP registration. */
  mobile?: string | null
  /** Mines this user may run live detection in (officers; admin-managed).
   *  mine_manager scope comes from mines.manager_id instead; admin unrestricted. */
  permitted_mine_ids?: string[]
  is_active: boolean
  /** True while the account holds an administrator-issued temporary password:
   *  the backend refuses every call except /auth/me and /auth/change-password. */
  must_change_password?: boolean
  created_at: string
  updated_at: string
}

/** Returned once by an administrator password reset (never retrievable again). */
export interface PasswordResetResult {
  user_id: string
  email: string
  temporary_password: string
  must_change_password: boolean
  sessions_revoked: boolean
}

export interface LoginResponse {
  access_token: string
  token_type: string
  user: User
}

// ---- MSG91 SMS OTP auth flows (same JWT auth system) ----

export interface OtpSendResponse {
  mobile_masked: string
  cooldown_seconds: number
  expires_in_minutes: number
}

export interface LoginOtpStartResponse {
  /** false -> account has no registered mobile; use classic login instead. */
  otp_required: boolean
  mobile_masked: string | null
  cooldown_seconds: number | null
  expires_in_minutes: number | null
}

export interface RegisterVerifyResponse {
  token: string
  mobile_masked: string
  expires_in_minutes: number
}

/**
 * Roles that can be granted by an admin-issued invitation code. There is no
 * public registration: every new account is created through a code whose
 * invitation record (never the client) decides the role.
 */
export type InvitableRole = Role
export type InvitationStatus = 'Active' | 'Used' | 'Expired' | 'Deleted'

/** Returned when the admin creates or regenerates an invitation code. */
export interface InvitationCreated {
  id: string
  role: Role
  full_name: string
  email: string
  /** The shareable code — stays visible in the management list until the
   *  invitation is used, expired or deleted (never hidden after creation). */
  code: string
  expires_at: string
}

export interface InvitationSummary {
  id: string
  role: Role
  full_name: string
  email: string
  /** Plaintext code while it exists (legacy rows may have none). */
  code: string | null
  status: InvitationStatus
  created_by: string | null
  created_at: string
  expires_at: string
}

/** Public pre-flight: what a valid code+email pair may show before the OTP step. */
export interface InvitationValidate {
  role: Role
  full_name: string
  expires_at: string
}

/** Final registration step: OTP-verified token + mandatory invitation code.
 *  The invitation record (server-side) decides email, full name and role. */
export interface RegisterCompleteRequest {
  token: string
  email: string
  password: string
  invitation_code: string
}

/** Successful registration always returns the same JWT shape as login. */
export type RegisterCompleteResponse = LoginResponse

export interface DeleteUserReport {
  detail: string
  user_id: string
  email: string
  role: Role
  detached: Record<string, number>
  deleted: Record<string, number>
}

export interface UserDeleteImpact {
  user_id: string
  email: string
  full_name: string
  role: Role
  is_active: boolean
  has_mobile: boolean
  has_password: boolean
  affected: {
    mines_managed: number
    incidents_reported: number
    inspections_led: number
    alerts_assigned: number
    corrective_actions_assigned: number
    pending_invitations_to_revoke: number
  }
}

export interface Mine {
  id: string
  name: string
  code: string
  mine_type: 'open_cast' | 'underground' | 'mixed'
  status: 'operational' | 'maintenance' | 'suspended' | 'closed'
  location: string
  latitude: number | null
  longitude: number | null
  manager_id: string | null
  description: string | null
  created_at: string
  updated_at: string
}

export interface ComplianceRule {
  id: string
  name: string
  description: string | null
  parameter: string
  operator: string
  threshold: number
  unit: string
  severity: Severity
  is_active: boolean
  mine_id: string | null
  created_at: string
  updated_at: string
}

export interface EnvironmentalReading {
  id: string
  mine_id: string
  parameter: string
  value: number
  unit: string
  threshold: number
  status: 'normal' | 'violation'
  source: string
  rule_id: string | null
  recorded_at: string
  created_at: string
}

export interface CameraEvent {
  id: string
  mine_id: string
  zone_id: string | null
  camera_id: string
  event_type: string
  detected_object: string | null
  zone_label: string | null
  confidence: number
  severity: Severity
  status: 'new' | 'investigating' | 'resolved'
  detection_source: 'simulated' | 'yolo' | 'opencv'
  model_version: string | null
  image_ref: string | null
  video_ref: string | null
  /** YOLO media metadata (nullable; added in the media-enhancement phase) */
  frame_number?: number | null
  video_timestamp?: number | null
  source_media_ref?: string | null
  occurred_at: string
  created_at: string
}

export interface RestrictedZone {
  id: string
  mine_id: string
  name: string
  description: string | null
  camera_id: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface Alert {
  id: string
  mine_id: string
  alert_type: string
  title: string
  description: string | null
  severity: Severity
  source: string
  status: 'new' | 'acknowledged' | 'investigating' | 'resolved'
  source_reading_id: string | null
  source_event_id: string | null
  assigned_to_id: string | null
  acknowledged_at: string | null
  resolved_at: string | null
  created_at: string
  updated_at: string
  // collaboration workflow
  department?: 'safety' | 'environmental' | string | null
  lifecycle?: AlertLifecycle | null
  investigation_notes?: string | null
  escalation_level?: number
  dismissed_reason?: string | null
}

export type AlertLifecycle =
  | 'new' | 'acknowledged' | 'investigating' | 'action_required'
  | 'pending_verification' | 'resolved' | 'dismissed'

export interface Incident {
  id: string
  mine_id: string
  reported_by_id: string | null
  title: string
  description: string | null
  category: string
  severity: Severity
  status: 'open' | 'investigating' | 'action_required' | 'resolved' | 'closed'
  evidence_ref: string | null
  occurred_at: string
  resolved_at: string | null
  created_at: string
  updated_at: string
  assigned_to_id?: string | null
  department?: string | null
  location?: string | null
  investigation_notes?: string | null
  closed_by_id?: string | null
}

export interface Inspection {
  id: string
  mine_id: string
  inspector_id: string | null
  inspection_type: string
  status: 'scheduled' | 'in_progress' | 'completed' | 'cancelled'
  scheduled_at: string
  completed_at: string | null
  compliance_result: 'compliant' | 'non_compliant' | 'partial' | 'pending'
  findings: string | null
  notes: string | null
  created_at: string
  updated_at: string
  /** Governance review workflow (nullable until first review action). */
  review_status?: 'pending' | 'under_review' | 'approved' | 'closed' | 'rejected' | null
  review_notes?: string | null
}

export interface CorrectiveAction {
  id: string
  incident_id: string | null
  inspection_id: string | null
  alert_id?: string | null
  mine_id?: string | null
  department?: string | null
  lifecycle?: 'open' | 'assigned' | 'in_progress' | 'submitted_for_verification' | 'overdue' | 'completed' | null
  submitted_at?: string | null
  verified_by_id?: string | null
  verified_at?: string | null
  verification_notes?: string | null
  description: string
  assigned_to_id: string | null
  priority: Severity
  status: 'pending' | 'in_progress' | 'completed' | 'overdue'
  due_date: string
  completion_date: string | null
  remarks: string | null
  created_at: string
  updated_at: string
}

// ---- Compliance engine / risk / dashboard ----

export interface IngestResult {
  reading_id: string
  mine_id: string
  parameter: string
  value: number
  status: 'COMPLIANT' | 'WARNING' | 'VIOLATION'
  threshold: number | null
  rule_id: string | null
  alert_generated: boolean
  alert_id: string | null
  message: string
}

export interface EvaluationResult {
  parameter: string
  value: number
  unit: string
  threshold: number | null
  operator: string | null
  rule_id: string | null
  status: 'COMPLIANT' | 'WARNING' | 'VIOLATION'
  severity: string | null
  message: string
}

export interface RiskFactor {
  factor: string
  points: number
  max_points: number
  detail: string
}

export interface RiskAssessment {
  mine_id: string
  mine_name: string
  score: number
  level: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'
  factors: RiskFactor[]
  counts: Record<string, number>
  disclaimer: string
}

// ---- Platform administration (admin-only API) ----

export interface AdminActivityEvent {
  id: string
  seq: number
  created_at: string
  actor_role: string | null
  action: string
  entity_type: string
  entity_id: string | null
  mine_id: string | null
}

export interface AdminOverview {
  mines: {
    total: number
    active: number
    inactive: number
    by_status: Record<string, number>
  }
  users: {
    total: number
    active: number
    inactive: number
    by_role: Record<string, number>
  }
  devices: {
    total: number
    active: number
    inactive: number
    online: number
    never_connected: number
    online_window_minutes: number
  }
  invitations: { pending: number }
  audit: { entries: number }
  recent_activity: AdminActivityEvent[]
  generated_at: string
}

export interface HealthComponent {
  status: string
  detail?: string
  provider?: string
  engine?: string
  version?: string
  configured?: boolean
}

export interface SystemHealth {
  api: HealthComponent
  database: HealthComponent
  ai_worker: HealthComponent
  storage: HealthComponent
  integrations: Record<string, HealthComponent>
  error_log: HealthComponent
  checked_at: string
}

export interface AdminRoleEntry {
  role: Role
  label: string
  users: number
  mine_access: string
  write_areas: string[]
}

export interface AdminRolesResponse {
  roles: AdminRoleEntry[]
  write_matrix: Record<string, string[]>
  notes: string[]
}

export interface PlatformConfig {
  editable: boolean
  note: string
  platform: Record<string, string | number | boolean>
  registration: Record<string, string | number | boolean | string[]>
  session_security: Record<string, string | number | boolean>
  platform_preferences: Record<string, string | number | boolean>
}

export interface DashboardSummary {
  mines_total: number
  mines_operational: number
  alerts_active: number
  alerts_critical: number
  incidents_open: number
  inspections_pending: number
  actions_overdue: number
  actions_pending: number
  compliance_rate: number
  readings_24h: number
  camera_events_24h: number
  alerts_by_severity: Record<string, number>
  incidents_by_category: Record<string, number>
  camera_events_by_type: Record<string, number>
  readings_trend: { date: string; parameter: string; avg_value: number; count: number }[]
  risk_distribution: Record<string, number>
  highest_risk_mines: { mine_id: string; mine_name: string; score: number; level: string }[]
  recent_alerts: {
    id: string; mine_id: string; title: string; severity: Severity
    status: string; alert_type: string; source: string; created_at: string
  }[]
  recent_camera_events: {
    id: string; mine_id: string; event_type: string; zone_label: string | null
    camera_id: string; confidence: number; severity: Severity; status: string
    detection_source: string; occurred_at: string
  }[]
  recent_readings: {
    id: string; mine_id: string; parameter: string; value: number; unit: string
    threshold: number; status: string; recorded_at: string
  }[]
  generated_at: string
  data_note: string
}


// ---- Collaboration: notifications, timeline, role panels ----
export interface InboxNotification {
  id: string
  mine_id: string | null
  category: string
  title: string
  body: string | null
  severity: string
  entity_type: string | null
  entity_id: string | null
  read_at: string | null
  created_at: string
  link: string | null
}

export interface TimelineEvent {
  seq: number
  action: string
  actor_role: string | null
  actor_name: string | null
  at: string
  detail: Record<string, unknown>
}

export interface RolePanelMetric { key: string; label: string; value: number; tone: 'neutral' | 'warn' | 'danger' }

export interface RolePanels {
  role: Role
  metrics: RolePanelMetric[]
  latest_readings?: { parameter: string; value: number; unit: string; status: string; threshold: number | null; recorded_at: string }[]
  by_department?: Record<string, { alerts: number; incidents: number; actions: number }>
  mines?: { mine_id: string; mine: string; open_alerts: number; critical_alerts: number; unresolved_incidents: number; overdue_actions: number }[]
}

export interface StaffMember { id: string; name: string; role: Role }
