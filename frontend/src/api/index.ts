import { api, apiUrl } from './client'
import type {
  AccountRole,
  AdminAnalytics,
  AdminAuditFilterOptions,
  AdminKnowledgeDetail,
  AdminKnowledgeList,
  AdminOverview,
  AdminTodo,
  AdminUser,
  AgentStatus,
  AgentModelConfig,
  Assessment,
  AuditLog,
  AssessmentSummary,
  CaptchaChallenge,
  ChatMessage,
  ConsentRecord,
  Conversation,
  ConversationDetail,
  EmergencyEvent,
  ExtractedDocument,
  FeedbackRecord,
  FileItem,
  IncidentOverview,
  KnowledgeSource,
  MetricRow,
  ModelCard,
  PageData,
  Plan,
  PlanSummary,
  Profile,
  ProfilePatchBody,
  RegistrationVerification,
  Reminder,
  ReportDetail,
  ReportRecord,
  ReportRecordDetail,
  RecordAnalysis,
  ReportSummary,
  RuntimeConfig,
  SecurityIncident,
  ServiceStatus,
  TokenPayload,
  TrackingSummary,
  Trend,
  UserInfo,
  PendingReading,
  WearableDevice,
  WearableStatus,
  WearableSyncResult,
} from './types'

export const authApi = {
  captcha: () => api<CaptchaChallenge>('/auth/captcha'),
  register: (
    username: string,
    password: string,
    role: AccountRole = 'user',
    adminCode?: string,
    verification: RegistrationVerification = { confirmPassword: '', captchaId: '', captchaAnswer: '' },
  ) =>
    api<TokenPayload>('/auth/register', {
      body: {
        username,
        password,
        confirm_password: verification.confirmPassword,
        captcha_id: verification.captchaId,
        captcha_answer: verification.captchaAnswer,
        role,
        ...(adminCode !== undefined ? { admin_code: adminCode } : {}),
      },
    }),
  login: (username: string, password: string, expectedRole?: AccountRole) =>
    api<TokenPayload>('/auth/login', {
      body: { username, password, ...(expectedRole ? { expected_role: expectedRole } : {}) },
    }),
  logout: (refreshToken: string) => api<null>('/auth/logout', { body: { refresh_token: refreshToken } }),
  me: () => api<UserInfo>('/users/me'),
  updateNickname: (nickname: string) =>
    api<UserInfo>('/users/me', { method: 'PATCH', body: { nickname } }),
  uploadAvatar: (file: Blob) => {
    const form = new FormData()
    form.append('upload', file, 'avatar.jpg')
    return api<UserInfo>('/users/me/avatar', { method: 'PUT', formData: form })
  },
  avatar: (url: string) => api<Blob>(url, { base: '', responseType: 'blob' }),
}

export const adminApi = {
  // /health/* 挂在 app 根路径（compose healthcheck 也用 /health/live），不在版本前缀下
  services: () => api<ServiceStatus>('/health/services', { base: '' }),
  incidents: (limit = 20, status?: string, severity?: string) =>
    api<SecurityIncident[]>('/admin/incidents', { params: { limit, status, severity } }),
  resolveIncident: (id: string) =>
    api<SecurityIncident>(`/admin/incidents/${id}/resolve`, { method: 'POST', body: {} }),
  users: (page = 1, pageSize = 20, filters?: { keyword?: string; role?: string; status?: string }) =>
    api<PageData<AdminUser>>('/admin/users', {
      params: { page, page_size: pageSize, ...filters },
    }),
  setRole: (id: string, role: AccountRole) =>
    api<AdminUser>(`/admin/users/${id}/role`, { method: 'PATCH', body: { role } }),
  setStatus: (id: string, status: 'active' | 'disabled') =>
    api<AdminUser>(`/admin/users/${id}/status`, { method: 'PATCH', body: { status } }),
  deleteUser: (id: string, confirmUsername: string) =>
    api<null>(`/admin/users/${id}`, { method: 'DELETE', params: { confirm_username: confirmUsername } }),
  overview: () => api<AdminOverview>('/admin/overview'),
  analytics: (days = 7) => api<AdminAnalytics>('/admin/analytics', { params: { days } }),
  todo: () => api<AdminTodo>('/admin/todo'),
  audits: (
    page = 1,
    pageSize = 20,
    filters?: {
      action?: string
      category?: string
      actor_user_id?: string
      result?: string
      abnormal_only?: boolean
      date_from?: string
      date_to?: string
    },
  ) =>
    api<PageData<AuditLog>>('/admin/audit-logs', {
      params: { page, page_size: pageSize, ...filters },
    }),
  auditFilters: () => api<AdminAuditFilterOptions>('/admin/audit-logs/categories'),
  auditExportUrl: (filters?: {
    action?: string
    category?: string
    actor_user_id?: string
    result?: string
    abnormal_only?: boolean
    date_from?: string
    date_to?: string
  }) => {
    const query = new URLSearchParams()
    Object.entries(filters ?? {}).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '' && value !== false) {
        query.set(key, String(value))
      }
    })
    const suffix = query.toString()
    return apiUrl(`/admin/audit-logs/export${suffix ? `?${suffix}` : ''}`)
  },
  incidentOverview: () => api<IncidentOverview>('/admin/incidents/overview'),
  runtime: () => api<RuntimeConfig>('/admin/runtime'),
  setRuntime: (payload: Partial<RuntimeConfig>) =>
    api<RuntimeConfig>('/admin/runtime', { method: 'PATCH', body: payload }),
  models: () => api<{ models: ModelCard[]; active_model_id: string }>('/admin/models'),
  createModel: (payload: Partial<ModelCard> & { model: string; api_key?: string }) =>
    api<ModelCard>('/admin/models', { method: 'POST', body: payload }),
  updateModel: (id: string, payload: Partial<ModelCard> & { api_key?: string }) =>
    api<ModelCard>(`/admin/models/${encodeURIComponent(id)}`, { method: 'PATCH', body: payload }),
  deleteModel: (id: string) =>
    api<null>(`/admin/models/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  activateModel: (id: string) =>
    api<ModelCard>(`/admin/models/${encodeURIComponent(id)}/activate`, { method: 'POST', body: {} }),
  agents: () => api<AgentStatus[]>('/admin/agents'),
  setAgentConfig: (name: string, payload: AgentModelConfig) =>
    api<{ name: string; label: string; model_config: AgentModelConfig }>(
      `/admin/agents/${encodeURIComponent(name)}`,
      { method: 'PATCH', body: payload },
    ),
  knowledge: () => api<{ chunks: number; sources: number; synced_at: string | null }>('/admin/knowledge'),
  knowledgeSources: (filters?: { keyword?: string; effective_status?: string }) =>
    api<AdminKnowledgeList>('/admin/knowledge/sources', { params: filters }),
  knowledgeDetail: (sourceId: string) =>
    api<AdminKnowledgeDetail>(`/admin/knowledge/sources/${encodeURIComponent(sourceId)}`),
  createKnowledge: (payload: KnowledgeSourcePayload) =>
    api<KnowledgeSource>(`/admin/knowledge/sources`, { body: payload }),
  importKnowledge: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<KnowledgeSource>('/admin/knowledge/import', { formData: form })
  },
  updateKnowledge: (sourceId: string, payload: Partial<KnowledgeSourcePayload>) =>
    api<KnowledgeSource>(`/admin/knowledge/sources/${encodeURIComponent(sourceId)}`, {
      method: 'PATCH',
      body: payload,
    }),
  deleteKnowledge: (sourceId: string) =>
    api<null>(`/admin/knowledge/sources/${encodeURIComponent(sourceId)}`, { method: 'DELETE' }),
  reindexKnowledge: () => api<{ synced: number; chunks: number }>('/admin/knowledge/reindex', { body: {} }),
}

/** 后台写入知识库的请求体，body 是 Markdown 正文 */
export type KnowledgeSourcePayload = {
  source_id: string
  title: string
  issuing_org?: string | null
  document_type?: string
  version?: string | null
  publish_date?: string | null
  effective_status?: 'active' | 'archived'
  applicable_population?: string | null
  dimensions?: string[]
  original_url?: string | null
  license_note?: string | null
  body: string
}

export const profileApi = {
  get: () => api<Profile>('/profiles/me'),
  patch: (payload: ProfilePatchBody) => api<Profile>('/profiles/me', { method: 'PATCH', body: payload }),
  addHistory: (payload: {
    history_type: string
    condition_code: string
    /** 自定义病名的展示名。预置编码留空 */
    condition_label?: string
    description?: string
  }) => api<{ id: string }>('/profiles/me/histories', { body: payload }),
  deleteHistory: (id: string) =>
    api<null>(`/profiles/me/histories/${id}`, { method: 'DELETE' }),
  upload: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<{ id: string; parse_status: string }>('/profiles/me/documents', { formData: form })
  },
  files: () => api<FileItem[]>('/profiles/me/documents'),
  deleteFile: (id: string) =>
    api<null>(`/profiles/me/documents/${id}`, { method: 'DELETE' }),
  reparseFile: (id: string) =>
    api<{ id: string; parse_status: string }>(`/profiles/me/documents/${id}/reparse`, { body: {} }),
  emergencyEvents: () => api<EmergencyEvent[]>('/profiles/me/emergency-events'),
  extracted: (id: string) => api<ExtractedDocument>(`/profiles/me/documents/${id}/extracted`),
  applyExtracted: (id: string, metricCodes: string[], profileKeys: string[]) =>
    api<{ applied: number; skipped: number; profile_applied: number }>(`/profiles/me/documents/${id}/apply`, {
      body: { metric_codes: metricCodes, profile_keys: profileKeys },
    }),
}

export const chatApi = {
  create: (title?: string) => api<{ id: string; thread_id: string }>('/conversations', { body: { title } }),
  list: () => api<Conversation[]>('/conversations'),
  detail: (id: string) => api<ConversationDetail>(`/conversations/${id}`),
  messages: (id: string) => api<ChatMessage[]>(`/conversations/${id}/messages`),
  remove: (id: string) => api<{ deleted: string }>(`/conversations/${id}`, { method: 'DELETE' }),
  clear: () => api<{ deleted: number }>('/conversations', { method: 'DELETE' }),
}

export const assessmentApi = {
  create: () => api<Assessment>('/assessments', { body: {} }),
  list: (page = 1, pageSize = 10) =>
    api<PageData<AssessmentSummary>>('/assessments', { params: { page, page_size: pageSize } }),
  latest: () => api<Assessment | null>('/assessments/latest'),
  detail: (id: string) => api<Assessment>(`/assessments/${id}`),
}

export const planApi = {
  generate: (durationDays: number, goal?: string) =>
    api<Plan>('/plans/generate', { body: { duration_days: durationDays, goal } }),
  list: (includeCancelled?: boolean) =>
    api<PlanSummary[]>('/plans', { params: includeCancelled ? { include_cancelled: true } : undefined }),
  detail: (id: string) => api<Plan>(`/plans/${id}`),
  rename: (id: string, title: string) =>
    api<{ id: string; title: string }>(`/plans/${id}/title`, { method: 'PATCH', body: { title } }),
  approve: (id: string, versionId: string) =>
    api<Plan>(`/plans/${id}/approve`, { body: { version_id: versionId } }),
  adjust: (id: string, reason: string) => api<{ version_id: string }>(`/plans/${id}/adjust`, { body: { reason } }),
  adjustmentFeedback: (id: string, versionId: string, feedback: string) =>
    api<{ version_id: string | null; feedback: string }>(`/plans/${id}/adjustment-feedback`, {
      body: { version_id: versionId, feedback },
    }),
  rejectVersion: (id: string, versionId: string) =>
    api<Plan>(`/plans/${id}/versions/${versionId}/reject`, { body: {} }),
  removeDraftTask: (id: string, versionId: string, taskId: string) =>
    api<Plan>(`/plans/${id}/versions/${versionId}/tasks/${taskId}`, { method: 'DELETE' }),
  shift: (id: string, startDate: string, reason?: string) =>
    api<Plan>(`/plans/${id}/shift`, { body: { start_date: startDate, reason } }),
  cancel: (id: string) => api<null>(`/plans/${id}/cancel`, { body: {} }),
  pause: (id: string) => api<Plan>(`/plans/${id}/pause`, { body: {} }),
  resume: (id: string) => api<Plan>(`/plans/${id}/resume`, { body: {} }),
  // 硬删除：任务与打卡记录一起没，调之前必须让用户确认
  remove: (id: string) => api<null>(`/plans/${id}`, { method: 'DELETE' }),
  // checkinDate 传任务自己的排期日：补打昨天要记在昨天，不传就落到今天
  tasteFeedback: (taskId: string, verdict: string, note?: string) =>
    api<{ dish_name: string; verdict: string; affected_style: string | null }>(
      `/tasks/${taskId}/taste-feedback`,
      { body: { verdict, note } },
    ),
  checkin: (
    taskId: string,
    status: string,
    feedback?: string,
    checkinDate?: string,
    tasteVerdict?: string,
  ) =>
    api<{ id: string; status: string }>(`/tasks/${taskId}/checkins`, {
      body: {
        status,
        feedback,
        checkin_date: checkinDate,
        taste_verdict: tasteVerdict,
      },
    }),
  updateDayMeals: (planId: string, date: string, payload: { note?: string }) =>
    api<Plan>(`/plans/${planId}/days/${date}/meals`, { method: 'PATCH', body: payload }),
  patchTask: (
    taskId: string,
    // 时间传 null 表示清空，省略字段表示不改，两者含义不同
    payload: { scheduled_date?: string; scheduled_time?: string | null; reminder_enabled?: boolean },
  ) =>
    api<{ id: string; scheduled_date: string; scheduled_time: string | null; reminder_enabled: boolean }>(
      `/tasks/${taskId}`,
      { method: 'PATCH', body: payload },
    ),
}

export const trackingApi = {
  addMetric: (metricCode: string, value: number, measuredAt: string, context: Record<string, unknown> = {}) =>
    api<{ id: string }>('/tracking/metrics', {
      body: { metric_code: metricCode, value, measured_at: measuredAt, context },
    }),
  addMetricBatch: (
    measuredAt: string,
    items: { metric_code: string; value: number; context?: Record<string, unknown> }[],
  ) =>
    api<{ count: number; measured_at: string; ids: string[] }>('/tracking/metrics/batch', {
      body: { measured_at: measuredAt, items },
    }),
  metrics: (page = 1, pageSize = 20, codes: string[] = [], days = 90) =>
    api<PageData<MetricRow>>('/tracking/metrics', {
      params: { page, page_size: pageSize, days, ...(codes.length ? { codes: codes.join(',') } : {}) },
    }),
  removeMetric: (id: string) => api<null>(`/tracking/metrics/${id}`, { method: 'DELETE' }),
  feedback: (payload: Record<string, unknown>) => api<{ id: string }>('/tracking/feedback', { body: payload }),
  feedbackList: (days = 30) => api<FeedbackRecord[]>('/tracking/feedback', { params: { days } }),
  summary: (planId?: string) => api<TrackingSummary>('/tracking/summary', { params: { plan_id: planId } }),
  trends: (codes: string[], days: number) =>
    api<Trend[]>('/tracking/trends', { params: { codes: codes.join(','), days } }),
  reassessment: (reason: string) => api<null>('/tracking/reassessment', { body: { reason } }),
}

export const reportApi = {
  list: () => api<ReportSummary[]>('/reports'),
  detail: (id: string) => api<ReportDetail>(`/reports/${id}`),
  remove: (id: string) => api<null>(`/reports/${id}`, { method: 'DELETE' }),
  createTracking: (planId: string) => api<ReportDetail>(`/plans/${planId}/report`, { body: {} }),
  exportUrl: (id: string) => apiUrl(`/reports/${id}/export`),
  printUrl: (id: string) => apiUrl(`/reports/${id}/print`),
  records: () => api<ReportRecord[]>('/reports/records'),
  createRecord: (payload: { title: string; record_date?: string | null; note?: string | null }) =>
    api<ReportRecord>('/reports/records', { body: payload }),
  recordDetail: (id: string) => api<ReportRecordDetail>(`/reports/records/${id}`),
  updateRecord: (id: string, payload: { title?: string; record_date?: string | null; note?: string | null }) =>
    api<ReportRecordDetail>(`/reports/records/${id}`, { method: 'PATCH', body: payload }),
  deleteRecord: (id: string) => api<null>(`/reports/records/${id}`, { method: 'DELETE' }),
  uploadRecordFile: (recordId: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api<{ id: string; original_filename: string; parse_status: string; parse_message: string | null }>(
      `/reports/records/${recordId}/files`,
      { formData: form },
    )
  },
  // 对单份文件跑 AI 识别。上传不再自动解析，这一步才是唯一会调模型的动作
  parseRecordFile: (recordId: string, fileId: string) =>
    api<{ id: string; parse_status: string; parse_message: string }>(
      `/reports/records/${recordId}/files/${fileId}/parse`,
      { body: {} },
    ),
  // 对整条记录生成 AI 分析。只吃已识别字段，结果落库保留
  analyzeRecord: (recordId: string) =>
    api<RecordAnalysis>(`/reports/records/${recordId}/analyze`, { body: {} }),
  clearRecordAnalysis: (recordId: string) =>
    api<null>(`/reports/records/${recordId}/analyze`, { method: 'DELETE' }),
  attachRecordFile: (recordId: string, fileId: string) =>
    api<ReportRecordDetail>(`/reports/records/${recordId}/files/${fileId}`, { body: {} }),
  detachRecordFile: (recordId: string, fileId: string) =>
    api<null>(`/reports/records/${recordId}/files/${fileId}`, { method: 'DELETE' }),
  filePreviewUrl: (fileId: string) => apiUrl(`/files/${fileId}/preview`),
  filePreviewBlob: (fileId: string) => api<Blob>(`/files/${fileId}/preview`, { responseType: 'blob' }),
  fileDownloadUrl: (fileId: string) => apiUrl(`/profiles/me/documents/${fileId}/download`),
}

export const reminderApi = {
  list: () => api<Reminder[]>('/reminders'),
  read: (id: string) => api<null>(`/reminders/${id}/read`, { body: {} }),
  readAll: () => api<{ updated: number }>('/reminders/read-all', { body: {} }),
}

export const knowledgeApi = {
  sources: () => api<KnowledgeSource[]>('/knowledge/sources'),
}

export const consentApi = {
  list: () => api<ConsentRecord[]>('/consents'),
  set: (consentType: string, granted: boolean) =>
    api<{ id: string; consent_status: string }>('/consents', {
      body: { consent_type: consentType, policy_version: 'v1', granted },
    }),
}

export const wearableApi = {
  status: () => api<WearableStatus>('/wearables/huawei'),
  authorize: () => api<{ url: string }>('/wearables/huawei/authorize'),
  sync: () => api<WearableSyncResult>('/wearables/huawei/sync', { body: {} }),
  unbind: () => api<null>('/wearables/huawei', { method: 'DELETE' }),
  // 小米。通道骨架已在后端留好，客户端未接入时 configured=false，前端据此隐藏入口
  xiaomiStatus: () => api<WearableStatus>('/wearables/xiaomi'),
  xiaomiAuthorize: () => api<{ url: string }>('/wearables/xiaomi/authorize'),
  // 设备台账：四类来源都从这里读，趋势页的设备清单用它
  devices: () => api<WearableDevice[]>('/wearables/devices'),
  removeDevice: (id: string) => api<null>(`/wearables/devices/${id}`, { method: 'DELETE' }),
  // 浏览器 Web Bluetooth 读到读数后回传，后端一律落 pending
  ingestBluetooth: (payload: {
    external_id: string
    device_name: string
    device_model?: string | null
    metric_code: string
    value: number
    unit: string
    measured_at?: string
  }) => api<{ id: string; status: string }>('/wearables/bluetooth/ingest', { body: payload }),
  // 待确认读数与逐条确认：确认过才进评估快照
  pending: (days = 30) => api<PendingReading[]>(`/wearables/pending?days=${days}`),
  confirmReading: (id: string) =>
    api<{ id: string; quality_status: string; verified_at: string | null }>(
      `/wearables/pending/${id}/confirm`,
      { body: {} },
    ),
}
