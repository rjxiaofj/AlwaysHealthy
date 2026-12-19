export interface ApiEnvelope<T> {
  code: string
  message: string
  data: T
  request_id: string
}

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface UserInfo {
  id: string
  username: string
  email: string | null
  role: string
  status: string
  created_at: string
  last_login_at: string | null
  nickname: string | null
  avatar_url: string | null
  avatar_updated_at: string | null
}

export interface CaptchaChallenge {
  captcha_id: string
  svg: string
}

export type RegistrationVerification = {
  confirmPassword: string
  captchaId: string
  captchaAnswer: string
}

export interface TokenPayload {
  access_token: string
  refresh_token: string
  expires_in: number
  user_id: string
  username: string
  role: string
}

/** 登录页的身份选项卡，同时作为后端的 expected_role / 注册 role */
export type AccountRole = 'user' | 'admin'

/** GET /health/services（挂在根路径，不在 /api/v1 下） */
export interface ServiceStatus {
  checkpointer: string
  embedding_backend: string
  llm_configured: boolean
  llm_model: string
  graph_loaded: boolean
}

/** 一张模型卡片。管理端回显原始密钥供核对，文件本身不进版本库 */
export interface ModelCard {
  id: string
  label: string
  model: string
  base_url?: string
  api_key?: string
  api_key_configured?: boolean
  embedding_backend?: string
  temperature?: string
  timeout?: string
}

/** GET /api/v1/admin/runtime，模型参数可在线改可回显 */
export interface RuntimeConfig {
  llm_model: string
  /** 管理端回显原始密钥，仅用于核对配置 */
  llm_api_key: string
  llm_api_key_configured: boolean
  embedding_backend: string
  models: ModelCard[]
  active_model_id: string
}

/** GET /api/v1/admin/agents 的单个 Agent 条目 */
export interface AgentStatus {
  name: string
  label: string
  group: string
  description: string
  loaded: boolean
  /** 该 Agent 已单独配置的模型端点字段，未出现的字段一律继承全局 */
  model_config: AgentModelConfig
}

/** 单个 Agent 可独立覆盖的模型端点字段，全部可选 */
export interface AgentModelConfig {
  base_url?: string
  model?: string
  api_key?: string
  temperature?: string
  timeout?: string
}

/** GET /api/v1/admin/overview 的统计总览 */
export interface AdminOverview {
  user_total: number
  admin_total: number
  open_incidents: number
  login_fail_today: number
  new_users_today: number
}

/** 看板里的一个分桶：key 给程序用，label 直接显示 */
export interface AnalyticsBucket {
  key: string
  label: string
  value: number
}

/** 看板折线上的一个点 */
export interface AnalyticsDay {
  date: string
  count: number
}

/** 总览主趋势里的一条线，自带日均、峰值与环比，前端不再算 */
export interface AdminTrendSeries {
  key: string
  label: string
  color: string
  points: AnalyticsDay[]
  total: number
  average: number
  peak: AnalyticsDay
  change_rate: number | null
}

/** 运行质量按天的成功/失败堆叠柱 */
export interface AdminRunQualityDay {
  date: string
  success: number
  failed: number
}

/** 运行质量：区间总数、成功率、平均耗时、按天明细 */
export interface AdminRunQuality {
  total: number
  success: number
  failed: number
  success_rate: number
  avg_duration_seconds: number | null
  by_day: AdminRunQualityDay[]
}

/** 总览右下角的账号小块 */
export interface AdminAccountSummary {
  total: number
  active: number
  disabled: number
  admins: number
}

/** GET /api/v1/admin/analytics，管理后台可视化数据 */
export interface AdminAnalytics {
  range: { start: string; end: string; days: number }
  trend: AdminTrendSeries[]
  run_quality: AdminRunQuality
  recent_actions: AuditLog[]
  account: AdminAccountSummary
}

/** 待办浮窗里的一条 */
export interface AdminTodoIncident {
  id: string
  title: string
  detail: string | null
  severity: string | null
  occurred_at: string | null
}

export interface AdminTodoRun {
  id: string
  title: string
  detail: string
  occurred_at: string | null
}

export interface AdminConfigRisk {
  key: string
  label: string
  detail: string
  to: string
}

/** GET /api/v1/admin/todo，待办浮窗三块 */
export interface AdminTodo {
  total: number
  incidents: { total: number; items: AdminTodoIncident[] }
  failed_runs: { total: number; items: AdminTodoRun[] }
  config_risks: AdminConfigRisk[]
}

/** GET /api/v1/admin/audit-logs/categories */
export interface AdminAuditFilterOptions {
  categories: { key: string; label: string }[]
  actors: { id: string; username: string }[]
}

/** 安全事件页可视化：分级分布、处置进度、近 7 天发生趋势 */
export interface IncidentOverview {
  range: { start: string; end: string; days: number }
  total: number
  open_total: number
  resolved_total: number
  resolution_rate: number
  by_severity: AnalyticsBucket[]
  occurred_trend: AnalyticsDay[]
}

/** GET /api/v1/admin/audit-logs 的单条审计记录，字段由 _decorate_audit 补中文名与分类 */
export interface AuditLog {
  id: string
  actor_user_id: string | null
  actor_username: string | null
  action: string
  action_label: string
  category: string
  category_label: string
  resource_type: string
  resource_id: string | null
  result: string
  /** result 的中文文案，页面与 CSV 导出用同一套，前端不必再自己映射 */
  result_label: string
  request_id: string | null
  created_at: string
}

/** GET /api/v1/admin/users 的账号元数据，后端 AdminUserOut 白名单 */
export interface AdminUser {
  id: string
  username: string
  email: string | null
  role: string
  status: string
  created_at: string
  last_login_at: string | null
}

/** GET /api/v1/security/incidents，后端由 security_repo.as_dict 拼出 */
export interface SecurityIncident {
  id: string
  incident_type: string
  severity: string | null
  description: string | null
  status: string
  occurred_at: string | null
  resolved_at: string | null
}

export interface MedicalHistory {
  id: string
  history_type: string
  condition_code: string
  /** 自定义病名的展示名，就是用户那句话。预置编码为 null */
  condition_label?: string | null
  description: string | null
  recorded_at: string
}

export interface Profile {
  id: string
  birth_date: string | null
  age: number | null
  age_years: number | null
  sex: string | null
  height_cm: number | null
  weight_kg: number | null
  bmi: number | null
  waist_cm: number | null
  occupation: string | null
  lifestyle: Record<string, unknown>
  profile_version: number
  medical_histories: MedicalHistory[]
}

// 空值统一用 null：后端按字段是否出现区分「不改」，按 null 识别「清空」，
// 所以这里不能写成可选字段，漏传一个键就等于那次编辑不生效
export interface ProfilePatchBody {
  birth_date: string | null
  sex: string | null
  height_cm: number | null
  weight_kg: number | null
  waist_cm: number | null
  occupation: string | null
  lifestyle: Record<string, number | string | boolean | null>
}

export interface RiskFactor {
  rule_id: string
  indicator: string
  label: string
  value: number | string | null
  unit: string
  message: string
  risk_level: string
}

// 这三个字段后端是可选字符串：规则引擎给的一定有，LLM 拼进来的可能只有 source_id
export interface EvidenceSource {
  source_id: string | null
  title: string | null
  version: string | null
  page: number | null
}

export interface Dimension {
  dimension: string
  level: string
  risk_factors: RiskFactor[]
  missing_data: string[]
  explanation: string
  limitations: string[]
  evidence_sources: EvidenceSource[]
}

export interface Recommendation {
  id: string
  dimension: string
  category: string
  priority: string
  title: string
  description: string
  action_items: string[]
  cautions: string[]
  requires_professional_consultation: boolean
}

export interface Assessment {
  id: string
  overall_level: string
  urgency: string
  rule_engine_version: string
  knowledge_version: string
  created_at: string
  profile_version: number
  dimensions: Dimension[]
  recommendations: Recommendation[]
}

export interface AssessmentSummary {
  id: string
  overall_level: string
  urgency: string
  created_at: string
  profile_version: number
}

export interface Task {
  id: string
  title: string
  category: string
  description: string | null
  scheduled_date: string
  scheduled_time: string | null
  frequency: string | null
  duration_minutes: number | null
  completion_criteria: string
  checkin_type: string
  reminder_enabled: boolean
  status: string
  checkin_status: string | null
  /** 口味标签：清淡、微辣、中辣、重辣、酸甜、咸鲜。只有三餐任务有 */
  taste?: string | null
  /** 纯菜名，不含「早餐 · 」前缀 */
  dish_name?: string | null
}

/** 快捷口味反馈的取值，与后端 dish_feedback.verdict 对应 */
export type TasteVerdict = 'good' | 'salty' | 'bland' | 'greasy' | 'never_again'


export interface PlanVersion {
  id: string
  version_no: number
  status: string
  change_reason: string | null
  created_at: string
  content: Record<string, unknown>
}

export interface PlanAdjustment {
  version_id: string | null
  reason: string | null
  status: string
  created_at: string
  feedback: string | null
}

export interface PlanPendingTask {
  id: string
  title: string
  category: string
  description: string | null
  completion_criteria: string
  scheduled_date: string
  scheduled_time: string | null
  duration_minutes: number | null
  /** 口味标签，只有三餐任务有。聊天卡上也要显示，让用户不点开就知道辣不辣 */
  taste?: string | null
  dish_name?: string | null
}

export interface PlanPendingVersion {
  id: string
  version_no: number
  change_reason: string | null
  tasks: PlanPendingTask[]
}

export interface Plan {
  id: string
  title: string
  duration_days: number
  start_date: string
  end_date: string
  status: string
  current_version_id: string | null
  assessment_id: string | null
  created_at: string
  goal: string
  cautions: string[]
  basis: Array<{ title: string | null; version: string | null }>
  dimensions: string[]
  adjustment: PlanAdjustment | null
  pending_version: PlanPendingVersion | null
  tasks: Task[]
  versions: PlanVersion[]
}

export interface PlanSummary {
  id: string
  title: string
  duration_days: number
  start_date: string
  end_date: string
  status: string
  created_at: string
  current_version_id: string | null
}

export interface Conversation {
  id: string
  title: string
  status: string
  created_at: string
  updated_at: string
  last_message: string | null
}

export interface ChatMessage {
  id: string
  role: string
  content: string
  message_type: string
  meta: Record<string, unknown>
  created_at: string
}

export interface RunInfo {
  id: string
  status: string
  run_type: string
  started_at: string
  completed_at: string | null
  error_code: string | null
  meta: Record<string, unknown>
}

/** GET /conversations/{id} 里的 run，只给会话恢复需要的最小字段 */
export interface ConversationRun {
  id: string
  status: string
  started_at: string
  meta: Record<string, unknown>
}

/** 最近一条 waiting_user 运行。meta 里带 approval_type / message / summary */
export interface PendingRun {
  run_id: string
  status: string
  meta: Record<string, unknown>
}

export interface ConversationDetail {
  id: string
  title: string
  status: string
  runs: ConversationRun[]
  pending: PendingRun | null
}

export interface ReportSummary {
  id: string
  report_type: string
  title: string
  created_at: string
}

/** GET /api/v1/reports/records 的一条报告记录（后端 ReportRecordOut） */
export interface ReportRecord {
  id: string
  title: string
  record_date: string | null
  note: string | null
  file_count: number
  parse_summary: string
  cover_file_id?: string | null
  created_at: string
  updated_at: string
}

/** GET /api/v1/reports/records/{id}，比列表多 files */
export interface ReportRecordDetail {
  id: string
  title: string
  record_date: string | null
  note: string | null
  file_count: number
  parse_summary: string
  cover_file_id?: string | null
  created_at: string
  updated_at: string
  files: FileItem[]
  /** AI 分析结果。没生成过为 null，生成后一直保留 */
  ai_analysis: RecordAnalysis | null
  ai_analyzed_at: string | null
}

export interface RecordAnalysisSection {
  heading: string
  paragraphs: string[]
  items: string[]
}

export interface RecordAnalysis {
  summary: string
  sections: RecordAnalysisSection[]
  source_files?: string[]
  source_file_names?: string[]
  metric_count?: number
  profile_field_count?: number
  pending_files?: string[]
  model?: string
  generated_at?: string
  raw?: string
}

export interface ReportSection {
  heading: string
  paragraphs: string[]
  items: string[]
}

export interface ReportDetail {
  id: string
  report_type: string
  title: string
  created_at: string
  content: {
    disclaimer?: string
    overall_level?: string
    urgency?: string
    sections: ReportSection[]
  }
}

export interface KnowledgeSource {
  source_id: string
  title: string
  issuing_org: string
  document_type: string
  version: string
  publish_date: string | null
  effective_status: string
  applicable_population: string
  dimensions: string[]
  original_url: string | null
  import_date: string
}

/** GET /api/v1/admin/knowledge/sources 的返回，chunks 是当前索引切片数 */
export interface AdminKnowledgeList {
  items: KnowledgeSource[]
  total: number
  chunks: number
}

/** GET /api/v1/admin/knowledge/sources/{id}，正文与章节只在后台返回 */
export interface AdminKnowledgeDetail {
  source_id: string
  meta: Record<string, unknown>
  body: string
  sections: { chapter: string; content: string; indexable: boolean }[]
  indexable_chunks: number
}

export interface Reminder {
  id: string
  notification_type: string
  title: string
  content: string
  related_object_id: string | null
  read_at: string | null
  created_at: string
}

export interface MetricPoint {
  measured_at: string
  value: number
}

/** GET /tracking/metrics 的一条测量明细 */
export interface MetricRow {
  id: string
  metric_code: string
  label: string
  value: number
  unit: string
  measured_at: string
  source_type: string
  context: Record<string, unknown>
}

export interface Trend {
  metric_code: string
  label: string
  unit: string
  points: MetricPoint[]
  latest: number | null
  average: number | null
  minimum: number | null
  maximum: number | null
  change: number | null
}

export interface TrackingSummary {
  period_start: string
  period_end: string
  completion_rate: number
  task_total: number
  task_completed: number
  metrics: Trend[]
  notes: string[]
}

export interface FileItem {
  id: string
  original_filename: string
  mime_type: string
  file_size: number
  parse_status: string
  created_at: string
  /** 已归档到的报告记录；为空表示还没归档 */
  report_record_id: string | null
}

export interface ExtractedField {
  metric_code: string
  label: string
  unit: string
  value: number
  raw: string
}

export interface ExtractedProfileField {
  field_key: string
  label: string
  unit: string
  value: string
  raw: string
}

export interface ExtractedDocument {
  id: string
  parse_status: string
  parse_message: string
  fields: ExtractedField[]
  profile_fields: ExtractedProfileField[]
}

export interface FeedbackRecord {
  id: string
  recorded_at: string
  mood_status: string | null
  fatigue_level: string | null
  physical_feeling: string | null
  execution_difficulty: string | null
  additional_feedback: string | null
}

export interface EmergencyEvent {
  id: string
  triggered_at: string
  trigger_reason: string
  matched_rules: Array<{ rule_id?: string; label?: string }>
  urgency: string
  response_status: string
}

export interface ConsentRecord {
  id: string
  consent_type: string
  label: string
  policy_version: string
  consent_status: string
  consented_at: string
  revoked_at: string | null
}

export interface WearableStatus {
  provider: string
  configured: boolean
  bound: boolean
  status: string
  scope: string | null
  access_expires_at: string | null
  last_sync_at: string | null
  last_error: string | null
  sync_metric: string
  /** 这台 provider 下的设备台账。四类来源都进这里 */
  devices?: WearableDevice[]
}

/** 设备台账的一行。capibility 是本代码库既有拼法，不要改成 capability */
export interface WearableDevice {
  id: string
  provider: 'huawei' | 'xiaomi' | 'bluetooth' | 'file'
  device_name: string
  device_model: string | null
  external_id: string | null
  status: string
  capibility: string[]
  last_sync_at: string | null
  last_error: string | null
}

/** 待确认的设备读数。用户在趋势页逐日确认后才进评估快照 */
export interface PendingReading {
  id: string
  metric_code: string
  label: string
  value: number
  unit: string
  measured_at: string
  provider: string | null
  device_type: string | null
}

export interface WearableSyncResult {
  provider: string
  written: number
  updated: number
  days: number
  last_sync_at: string
}

export interface ConfirmationPayload {
  run_id: string
  approval_type: 'profile' | 'plan' | 'plan_draft' | 'history'
  message: string
  summary: Record<string, unknown>
  assessment_id: string | null
  plan_id: string | null
  plan_version_id: string | null
}

/** 既往史确认卡上的一条候选。id 由后端生成，回传时原样带回 */
export interface HistoryCandidate {
  id: string
  /** add 表示新记一条，remove 表示用户说这个病已经没有了 */
  action: 'add' | 'remove'
  history_type: 'personal' | 'family' | 'allergy'
  condition_code: string
  /** 自定义条目的展示名，就是用户说的那句话；预置编码为空 */
  condition_label: string
  /** 始终为可读中文名（优先原话，其次标准编码对应的中文病名），供确认卡直接展示 */
  display_name?: string
  /** 规范名建议。为空表示这条没有可改写的说法 */
  suggested_code: string
  suggested_label: string
}

/** 三选：按规范名记 / 按原话记 / 不记 */
export type HistoryChoice = 'normalized' | 'verbatim' | 'drop'
