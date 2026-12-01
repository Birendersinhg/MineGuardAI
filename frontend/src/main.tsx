import './styles.css'
import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import App from './App'
import { AuthProvider } from './context/AuthContext'
import { MineSelectionProvider } from './context/MineSelectionContext'
import { RequireAuth } from './components/RequireAuth'
import Layout from './components/Layout'
import LoginPage from './pages/LoginPage'
import ChangePasswordPage from './pages/ChangePasswordPage'
import RegisterPage from './pages/RegisterPage'
import DashboardPage from './pages/DashboardPage'
import RiskPage from './pages/RiskPage'
import MinesPage from './pages/MinesPage'
import MineDetailPage from './pages/MineDetailPage'
import EnvironmentPage from './pages/EnvironmentPage'
import CompliancePage from './pages/CompliancePage'
import AlertsPage from './pages/AlertsPage'
import IncidentsPage from './pages/IncidentsPage'
import InspectionsPage from './pages/InspectionsPage'
import { OfflineInspectionsPage } from './pages/OfflineInspectionsPage'
import { AiToolsPage } from './pages/AiToolsPage'
import CorrectiveActionsPage from './pages/CorrectiveActionsPage'
import ZonesPage from './pages/ZonesPage'
import CameraEventsPage from './pages/CameraEventsPage'
import LiveDetectionPage from './pages/LiveDetectionPage'
import UsersPage from './pages/UsersPage'
import ProfilePage from './pages/ProfilePage'
import {
  AiWorkbenchPage,
  AuditLogPage,
  EmergencyPage,
  GeofencePage,
  GovernanceCompliancePage,
  GovernanceRiskPage,
  NotificationsPage,
  TelemetryPage,
  WorkforcePage,
} from './pages/GovernancePages'
import { ReportsPage } from './pages/ReportsPage'
import AdminMinesPage from './pages/admin/AdminMinesPage'
import RolesPage from './pages/admin/RolesPage'
import DevicesPage from './pages/admin/DevicesPage'
import SystemHealthPage from './pages/admin/SystemHealthPage'
import SystemConfigPage from './pages/admin/SystemConfigPage'
import AdminNotificationsPage from './pages/admin/AdminNotificationsPage'
import AdminReportsPage from './pages/admin/AdminReportsPage'
import { ToastProvider } from './components/ui'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <MineSelectionProvider>
        <ToastProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/change-password" element={<RequireAuth><ChangePasswordPage /></RequireAuth>} />
          <Route path="/register" element={<RegisterPage />} />
          <Route element={<RequireAuth><Layout /></RequireAuth>}>
            <Route path="/" element={<App />} />
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/risk" element={<RiskPage />} />
            <Route path="/mines" element={<MinesPage />} />
            <Route path="/mines/:mineId" element={<MineDetailPage />} />
            <Route path="/environment" element={<EnvironmentPage />} />
            <Route path="/compliance" element={<CompliancePage />} />
            <Route path="/alerts" element={<AlertsPage />} />
            <Route path="/incidents" element={<IncidentsPage />} />
            <Route path="/inspections" element={<InspectionsPage />} />
            <Route path="/governance/offline-inspections" element={<OfflineInspectionsPage />} />
            <Route path="/governance/ai-tools" element={<AiToolsPage />} />
            <Route path="/corrective-actions" element={<CorrectiveActionsPage />} />
            <Route path="/zones" element={<ZonesPage />} />
            <Route path="/camera-events" element={<CameraEventsPage />} />
            <Route path="/live-detection" element={<LiveDetectionPage />} />
            <Route path="/governance/compliance" element={<GovernanceCompliancePage />} />
            <Route path="/governance/workforce" element={<WorkforcePage />} />
            <Route path="/governance/emergency" element={<EmergencyPage />} />
            <Route path="/governance/telemetry" element={<TelemetryPage />} />
            <Route path="/governance/geofencing" element={<RequireAuth roles={['safety_officer']}><GeofencePage /></RequireAuth>} />
            <Route path="/governance/risk" element={<GovernanceRiskPage />} />
            <Route path="/governance/audit" element={<AuditLogPage />} />
            <Route path="/governance/reports" element={<ReportsPage />} />
            <Route path="/governance/notifications" element={<NotificationsPage />} />
            <Route path="/governance/ai" element={<AiWorkbenchPage />} />
            <Route path="/users" element={<RequireAuth roles={['admin']}><UsersPage /></RequireAuth>} />
            {/* Platform administration — admin-only pages; the backend re-checks every role. */}
            <Route path="/admin/mines" element={<RequireAuth roles={['admin']}><AdminMinesPage /></RequireAuth>} />
            <Route path="/admin/roles" element={<RequireAuth roles={['admin']}><RolesPage /></RequireAuth>} />
            <Route path="/admin/devices" element={<RequireAuth roles={['admin']}><DevicesPage /></RequireAuth>} />
            <Route path="/admin/system-health" element={<RequireAuth roles={['admin']}><SystemHealthPage /></RequireAuth>} />
            <Route path="/admin/system-configuration" element={<RequireAuth roles={['admin']}><SystemConfigPage /></RequireAuth>} />
            <Route path="/admin/notifications" element={<RequireAuth roles={['admin']}><AdminNotificationsPage /></RequireAuth>} />
            <Route path="/admin/reports" element={<RequireAuth roles={['admin']}><AdminReportsPage /></RequireAuth>} />
            <Route path="/profile" element={<ProfilePage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </ToastProvider>
        </MineSelectionProvider>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>,
)
