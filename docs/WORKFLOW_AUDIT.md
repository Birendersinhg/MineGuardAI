# MineGuardAI — Workflow & Collaboration Audit (Phases 1–5)

Status: **Phases 1-5 (analysis) were followed by implementation of the proposal; see "Implementation status" at the end.**
Evidence is cited as `file:line` from the repository at commit `9ff0a2e`.

---

## 1. Existing architecture (what actually exists)

Frontend (React/Vite) → `/api/...` FastAPI routers → services → SQLAlchemy models (`backend/app/database/models.py`, 31 tables).

| Area | Frontend page | API router | Service | Model(s) |
|---|---|---|---|---|
| Alerts | AlertsPage | `api/v1/alerts.py` | CrudService | `Alert` |
| Incidents | IncidentsPage | `api/v1/incidents.py` | CrudService | `Incident` |
| Inspections | InspectionsPage, OfflineInspectionsPage | `inspections.py` + `governance.py` (templates, checklist, submit, review) | `services/governance/inspections.py` | `Inspection`, `InspectionTemplate*`, `InspectionChecklistItem` |
| Corrective actions | CorrectiveActionsPage | `corrective_actions.py` | `services/governance/sla.py` | `CorrectiveAction` |
| Live PPE | LiveDetectionPage | `live_detect.py`, `detect.py`, `ai.py` | `yolo_detection`, `ppe_policy`, `safety_rules`, `camera_pipeline`, `detectors/` | `CameraEvent`, `Alert` |
| Environment | EnvironmentPage | `environmental_readings.py`, `compliance_rules.py` | `services/compliance.py` | `EnvironmentalReading`, `ComplianceRule`, `Alert` |
| Emergency | GovernancePages | `governance.py` (`emergency_router`) | — | `EmergencyEvent` |
| Notifications | GovernancePages / admin | `governance.py` (`notifications_router`) | `sla.py` | `Notification` |
| Audit | AuditLog pages | `governance.py`, `auth.py`, `users.py` | `audit_chain.py` (hash-chained) | `AuditEvent` |
| Dashboard | DashboardPage | `dashboard.py` | `services/dashboard.py` | aggregates (mine-scoped, DB-derived) |
| RBAC | RequireAuth, `nav.ts` | `core/roles.py` (`WRITE_ROLES`), `core/mine_scope.py` | — | `User.role`, `Mine.manager_id`, `User.permitted_mine_ids` |

Strong foundations to **reuse, not replace**: `WRITE_ROLES` map, `mine_scope` isolation (used by every router, tested in `test_mine_isolation.py`), the tamper-evident `audit_events` hash chain (already keyed by `entity_type/entity_id/mine_id`), `notifications` (already has `dedupe_key`, `entity_type/entity_id`, `read_at`), `evidence` (already links incident / corrective action / camera event / emergency), inspection review lifecycle with "nobody approves their own inspection".

No background scheduler exists anywhere (`sla.py` header: "lazy, no daemon"). Render's free instance also sleeps, so a daemon would be unreliable.

## 2. Problems found (verified in code)

**P1 — There is no Government Officer role.** Roles are exactly `admin, mine_manager, safety_officer, environmental_officer` (`frontend/src/api/types.ts:10`). `admin.py:40` simply *labels* `environmental_officer` as "Government Officer", and `nav.ts` comments mention a Government Officer that has no role. Your brief (oversight of both mines, Scenario 6) needs a distinct, read-only, cross-mine role. Decision needed (see §9).

**P2 — Alerts are isolated records.** None of the four alert-creation paths (`camera_pipeline.py:97`, `camera_pipeline.py:238` live YOLO, `compliance.py:110` environmental, manual `alerts.py:66`) creates a notification. Nobody is told.

**P3 — Wrong/no routing.** Live PPE alerts are assigned to the **mine manager** (`camera_pipeline.py` ~L237), not the Safety Officer. Environmental alerts are never assigned. There is no category→department mapping.

**P4 — Alert lifecycle is too thin and unsafe.** Statuses `new/acknowledged/investigating/resolved` (`schemas/alert.py:9`): no action-required, no pending-verification, no dismissal-with-reason. Any of three roles can resolve **any** alert (an Environmental Officer can resolve a PPE alert). `DELETE /alerts/{id}` is allowed to every writer — critical safety alerts can be silently deleted (`alerts.py:114`). No audit record on any alert change.

**P5 — Assignment is unchecked.** `_validate_assignee` only checks the user exists — not that they are in the alert's mine or in the right department (`alerts.py:22`, same in corrective actions/incidents).

**P6 — Incidents have no ownership or workflow rules.** No assignee, no department, no location. Any writer can jump `open → closed` (`incidents.py` PATCH). Only safety officer / mine manager can create or report incidents — an Environmental Officer cannot report an environmental incident. No delete protection, no audit.

**P7 — Corrective actions can self-complete.** The assignee can PATCH `status=completed` themselves (`corrective_actions.py`); there is no submit/verify step, no verifier fields, no link to alerts (only `incident_id`/`inspection_id`), and mine is *derived* from the incident/inspection, so an alert-sourced action cannot have a mine. Statuses are `pending/in_progress/completed/overdue`. Deletable. No audit.

**P8 — Overdue escalation is partial and has a leak.** `sla.escalate_overdue` (a) runs only when someone calls the endpoint, (b) sweeps **all mines** for any writer, (c) notifies only the assignee, never the manager, (d) only high/critical, and (e) when `assigned_to_id` is NULL it creates `user_id=NULL` notifications, which `list_notifications` returns to **every user of every mine** (`governance.py:1298`).

**P9 — Inspection workflow is split in two.** Legacy `status` (`scheduled/in_progress/completed/cancelled`) and governance `review_status` (`draft…closed`) run in parallel; the legacy PATCH changes results with no audit. A failed inspection does **not** create a corrective action. The Environmental Officer is not in `WRITE_ROLES["inspections"]`, so cannot conduct environmental inspections (only templates). **Bug:** the review audit payload is written after the status is overwritten, so it records `from == to` (`governance.py` ~L358: `payload={"from": insp.review_status, "to": target}` runs after `insp.review_status = target`).

**P10 — Notifications barely exist.** Created only for emergencies and the SLA sweep. Emergencies notify *every* permitted user regardless of severity (no routing/priority). No unread badge in the shell; no deep link.

**P11 — Audit coverage is patchy.** `audit_chain.append_event` is called from auth, users, user_management, governance, reports only. Alerts, incidents, corrective actions and the legacy inspection endpoints write **no** audit record. No per-record timeline view exists.

**P12 — PPE violations alert on a single frame.** The default live path creates an event/alert from one frame, with only a time cooldown (`_recent_event_exists`). There is no N-of-M confirmation, and tracked-person association exists only in the opt-in `person_anchor` strategy. With the lowered thresholds from the last change, confirmation matters more.

**P13 — Dashboard is one-size-fits-all.** One `DashboardSummary` is served to all non-admin roles (scoping is correct, content is not role-specific; e.g. no "overdue actions by department", "pending investigations", "gas trend" panels).

**P14 — Navigation.** Mine Manager, Safety Officer **and Environmental Officer** share one sidebar (`OPERATIONAL_NAV`). Environmental Officers see Live Detection, Camera Events, Emergency, Mines. Duplicates/overlaps: *Risk Overview* vs *Risk Score*; *Compliance Status* vs *Compliance Rules*; *Environmental* vs *Telemetry*; two separate Notifications routes (`/admin/…` and `/governance/…`).

**Verified working (keep):** mine isolation on every router; admin kept out of operational writes; dashboard numbers are DB-derived; evidence hashing; inspection "no self-approval" rule.

## 3. Proposed role responsibilities (kept to the existing role names)

| Role | Owns | Does **not** own |
|---|---|---|
| admin | users, mines registry, devices, system config/health, platform audit, platform alerts | investigating mine incidents |
| mine_manager | mine operations, assigns actions/resources, schedules inspections, sees all mine alerts, escalation target | verifying technical closure |
| safety_officer | PPE/safety alerts, incidents, hazards, safety inspections, verifies safety actions | environmental alerts |
| environmental_officer | gas/air/temperature alerts, env inspections, env violations, verifies env actions | PPE/camera features |
| *government_officer (proposed, new)* | read-only oversight across assigned/all mines, reports | any write except oversight notes |

## 4. Role × feature × permission matrix (proposed; ✔ = allowed, own = own records only, dept = own department only)

| Feature | admin | mine_manager | safety_officer | environmental_officer | government_officer |
|---|---|---|---|---|---|
| Users / roles / mines registry | **full** | view own mine | – | – | – |
| Devices / system health / config | **full** | – | view | view | – |
| Alerts: view | platform only | mine | mine (safety+all read) | mine (env+all read) | all, read |
| Alerts: acknowledge / investigate | – | ✔ | dept | dept | – |
| Alerts: assign | – | ✔ (to mine staff) | dept | dept | – |
| Alerts: verify / resolve | – | – (cannot self-close) | dept | dept | – |
| Alerts: dismiss false positive | – | – | dept + reason | dept + reason | – |
| Alerts: **delete** | – | – | – | – | – (removed; dismiss instead) |
| Incidents: report | – | ✔ | ✔ | ✔ (new) | – |
| Incidents: investigate / close | – | assign, view | dept | dept | – |
| Inspections: schedule/assign | – | ✔ | – | – | oversight (if enabled) |
| Inspections: conduct | – | ✔ | safety | environmental (new) | – |
| Inspections: review/approve | ✔ scoped manager | ✔ | – | – | read |
| Corrective actions: create | – | ✔ | dept | dept | – |
| Corrective actions: update progress | – | assignee | assignee | assignee | – |
| Corrective actions: **verify** | – | – | dept (not assignee) | dept (not assignee) | – |
| Notifications | platform | own | own | own | oversight feed |
| Audit log / timeline | all | own mine | own mine | own mine | all, read |
| Reports | admin | mine | safety | env | oversight |

Backend enforcement stays in `core/roles.py` (extend `WRITE_ROLES` + add department checks); the frontend nav is only a convenience and mirrors the same map.

## 5. Alert routing and escalation matrix (proposed defaults — all configurable via settings)

| Category (source) | Primary | Also notified | Critical | High | Medium/Low |
|---|---|---|---|---|---|
| PPE missing helmet/vest/gloves (camera/yolo) | safety_officer(s) of mine | mine_manager | immediate, escalate to manager if unacknowledged | priority | in-app only |
| Fall detected | safety_officer | mine_manager | immediate | immediate | – |
| Structural hazard | safety_officer | mine_manager | immediate | priority | normal |
| Methane / CO / gas (compliance engine) | environmental_officer | mine_manager (+ emergency flow) | immediate | priority | normal |
| Air quality / temp / humidity | environmental_officer | mine_manager | immediate | priority | normal |
| Environmental violation | environmental_officer | mine_manager | immediate | priority | normal |
| Inspection failure | inspecting officer | mine_manager | – | priority | normal |
| Overdue corrective action | assignee | mine_manager + dept officer | immediate | priority | normal |
| Platform / device failure | admin | – | immediate | priority | normal |

Escalation defaults (placeholders, **not** regulatory deadlines — the operator must set them): unacknowledged critical → manager after `ESCALATE_CRITICAL_MINUTES=15`; unacknowledged high → `60`; overdue action → at due date, then daily; repeated unresolved violation (≥3 in 24 h) → raise visibility. Government oversight sees critical/high and unresolved-overdue summaries only, not routine noise.

## 6. Lifecycles (proposed, mapped onto existing enums to avoid migrations of old rows)

**Alert:** `new → acknowledged → investigating → action_required → pending_verification → resolved`; plus `dismissed` (reason mandatory, audited). Existing `new/acknowledged/investigating/resolved` rows stay valid. Never auto-resolved by a later clean AI frame. Transitions validated server-side; resolution requires the department officer who is not blocked by self-verify rules.

**Incident / report:** `open(submitted) → investigating(reviewed+assigned) → action_required → resolved(pending verification) → closed`. Existing enum already has 4 of 5; add `reviewed` handling via assignment, not a new table. Reporter sees status of their own report.

**Inspection:** keep `status` for scheduling/execution and `review_status` for approval, but present **one** combined state in the UI (`scheduled → assigned → in_progress → completed → findings_review → corrective_action → verification → closed`) derived from both, so no second state machine is invented. Failed items auto-create (or link) one corrective action per finding, de-duplicated by a source key.

**Corrective action:** `open/pending → assigned → in_progress → submitted_for_verification → verified → completed`; `overdue` is computed. Verifier must be an authorized officer ≠ assignee.

## 7. Notification and timeline architecture (reuse existing tables)

- One `notify()` service on top of the existing `notifications` table (already has `dedupe_key`, `entity_type/id`, `severity`, `read_at`). Recipients resolved from routing rules + mine assignment + role. Dedupe key `"{entity}:{id}:{event}:{user}"` ⇒ no per-frame spam.
- Add `link` (derived from entity type/id) and unread count endpoint + shell bell badge. Remove the NULL-user broadcast behaviour (mine-scoped only).
- **Shared timeline = existing `audit_events`**, queried by `entity_type + entity_id` (hash chain preserved). No new table.
- Transactions: alert/incident create + assignment + notifications + audit in one DB transaction (`flush`, single `commit`); idempotency via dedupe keys and "open duplicate" checks.
- Escalation: idempotent `escalate()` invoked lazily on dashboard/notification reads **and** by a token-protected `POST /api/internal/escalate` that an external free scheduler can call (no daemon on a sleeping instance).

## 8. Proposed changes and impact

### Schema (additive only; no drops, no rewrites; applied via the existing `auto_migrate.py` self-heal + `schema.sql` additions; new tables: **none**)
| Table | New columns |
|---|---|
| `alerts` | `category`, `department`, `investigation_notes`, `escalation_level`, `escalated_at`, `dismissed_reason`, `dismissed_by_id` |
| `incidents` | `assigned_to_id`, `department`, `location`, `closed_by_id`, `closed_at` |
| `corrective_actions` | `alert_id` (FK), `mine_id` (denormalised source mine), `department`, `submitted_at`, `verified_by_id`, `verified_at`, `verification_notes` |
| `users` | optional `department` (derived from role if absent) |
| role | `government_officer` value (no schema change — `role` is a string) |

Indexes: `alerts(mine_id,status,severity)`, `alerts(department,status)`, `corrective_actions(mine_id,status,due_date)`, `notifications(user_id,read_at)`.

Impact: existing rows keep working (new columns nullable, old enum values valid). Risk: production runs `auto_migrate` at startup — it adds nullable columns only, but it **would apply to Supabase on deploy**, so deployment stays a separate, approved step. All work is developed and tested against the local SQLite dev DB.

### Backend
1. `services/workflow.py` (new): routing table, `notify()`, transition validators, dedupe, escalation.
2. `alerts.py`: transitions + role/department checks, dismiss-with-reason, remove DELETE (replace with dismiss), audit on every change, assignee must be in-mine staff.
3. `incidents.py`: assignment, state-machine, reporter visibility, env officer may report, remove DELETE for non-draft, audit.
4. `corrective_actions.py`: submit/verify endpoints, verifier ≠ assignee, link to alerts, mine denormalised, audit, no self-complete.
5. Inspections: auto-create/link corrective action on failed finding; env officer may conduct `environmental` inspections; fix the `from/to` audit bug; single combined status in API response.
6. Creation paths (`camera_pipeline`, live YOLO, `compliance.py`) route via `workflow.route_alert()` (department officers + manager) instead of assigning only the manager.
7. PPE confirmation: N-of-M frame confirmation (default 2 of 4 within ~6 s) before a persistent violation; current-frame detections stay separate from confirmed violations; a missed frame never closes a confirmed violation.
8. Escalation: mine-scoped, notifies assignee + manager, dedupes, includes all severities per config; fix NULL-user broadcast.
9. `government_officer` role (read-only, all mines or assigned set) in `roles.py`, `mine_scope.py`, `admin.py` labels (remove the mislabel hack), registration/invitation.

### Frontend
- Alerts/Incidents/Actions pages: lifecycle buttons that match allowed transitions, assignee picker limited to mine staff, dismiss-with-reason dialog, verification panel, per-record **timeline** drawer (from audit events), deep links from notifications.
- Shell: notification bell with unread count; one Notifications route.
- Role-specific dashboards (data from real queries) and trimmed sidebars: separate `ENVIRONMENTAL_NAV` (drops Live Detection, Camera Events, Mines) and `SAFETY_NAV`/`MANAGER_NAV`; merge *Risk Overview/Risk Score*, *Compliance Status/Rules* into single pages with tabs; add `GOVERNMENT_NAV`.
- Incident report form usable by every operational role; reporter "My reports" status view.

### Removed / reorganised (nothing deleted without need)
Env Officer: hide Live Detection, Camera Events, Mines (no env responsibility; routes/endpoints remain). Merge duplicate Risk and Compliance entries. Single Notifications entry. `DELETE` of alerts removed in favour of dismissal (audited).

### Tests (to add)
Isolation per role and mine; cross-department resolution blocked; self-verify blocked; no silent delete; Scenarios 1–6 end-to-end against the local DB with record assertions; dedupe (no per-frame notifications); idempotent escalation; migration is additive.

## 9. Decisions needed before implementation

1. **Government Officer:** add a new read-only `government_officer` role (recommended), or keep treating `environmental_officer` as the "Government Officer" label?
2. **Scope/phasing:** all of the above in one pass, or in the order **(a)** routing + notifications + alert/incident/action lifecycle + audit, **(b)** inspections + incident reporting + role sidebars/dashboards, **(c)** PPE confirmation + escalation scheduler?
3. **Database for development:** confirm I should use the local SQLite dev DB (`backend/mineguardai.dev.db`) and leave Supabase untouched until you approve a deploy.

## 10. Remaining limitations (known up front)

- Default escalation intervals are placeholders; regulatory deadlines must come from the mine's compliance officer.
- The PPE model can't see boots; footwear rules remain out of scope until a model with that class exists.
- No SMS/e-mail channel is configured; notifications are in-app only (never faked as "sent").
- A free-tier host can't run a continuous scheduler; escalation is lazy plus an externally triggered endpoint.


---

## 11. Implementation status (what was actually built)

Decisions taken: new read-only `government_officer` role (scoped by `permitted_mine_ids`), development and tests on local SQLite only.

**Schema (additive, nullable; no new tables):** `alerts` (department, stage, investigation_notes, escalation_level/at, dismissed_reason/by, resolved_by), `incidents` (assigned_to, department, location, investigation_notes, closed_by/at), `corrective_actions` (mine_id, alert_id, department, created_by, submitted_at, verified_by/at, verification_notes, source_key). Added by the existing startup self-heal. Production CHECK constraints for `users.role`, `role_invitations.role` and `corrective_actions` source are **widened** (never narrowed) by `auto_migrate._widen_check_constraints`, found by definition, PostgreSQL only.

**Backend:** `services/workflow.py` (routing, lifecycles, notify, escalate, audit), `services/ppe_confirm.py`, `api/v1/collab.py` (notifications, timeline, role dashboards, mine staff, escalation hook), rewritten alert/incident/action lifecycles, inspection failure to corrective action, environmental officer inspections, inspection audit `from/to` bug fixed, NULL-user notification leak fixed, DELETE of alerts/incidents/actions/inspections now refused (409).

**Frontend:** alert lifecycle UI (acknowledge, investigate, action required, verification, dismiss with reason, assign), timeline drawer on alerts/incidents/actions, action submit/verify, incident reporting for every operational role, notification inbox with deep links and unread badge, role-specific dashboard panels, role-filtered sidebars, Government Officer role in all user/admin screens.

**Tests:** `tests/test_collab_workflow.py` (22 tests: scenarios 1-6 plus isolation, admin, dismissal, assignment, bypass, notification scoping/dedupe, escalation idempotency, PPE confirmation). Full suite 373 passed.

**Not done / limitations:** PostgreSQL constraint widening is written but could not be executed against a PostgreSQL server in this environment (tests use SQLite); it is wrapped so a failure cannot stop start-up. PPE confirmation covers the default live path (not the opt-in person-anchor / YOLO-World strategies). Repeated-violation escalation and per-mine configurable thresholds are not implemented. No SMS/e-mail channel. Escalation intervals are placeholders. Footwear remains undetectable by the current model.
