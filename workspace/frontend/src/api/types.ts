/**
 * 后端 API 类型定义集中地（frontend-design.md §3/§6）。
 * 全部按后端 routers 实际响应字段核对（2026-11-16 审查通读），前端不发明字段。
 */

/** 批次状态机：pending → running → done / interrupted / failed */
export type BatchStatus = 'pending' | 'running' | 'done' | 'interrupted' | 'failed'

/** 页 0 列表行：GET /api/batches 元素 */
export interface Batch {
  batch_id: number
  name: string
  status: BatchStatus | null
  materials: {
    assignment: boolean
    submissions: boolean
    roster: boolean
  }
  students_count: number
  created_at: string | null
}

/** GET /api/batches/{id} 批次概览（上传页回显三材料） */
export interface BatchDetail {
  ok: true
  batch_id: number
  name: string
  status: BatchStatus | null
  /** 批次来源与雨课堂原试卷定位信息（契约页「打开试卷」分流用） */
  source: 'manual' | 'yuketang' | string
  yuketang_classroom_id: number | null
  yuketang_exam_id: number | null
  materials: {
    assignment: boolean
    submissions: boolean
    roster: boolean
  }
  created_at: string | null
}

/** GET /api/batches/{id}/assignment-content：作业要求 DOCX 纯文本预览 */
export interface AssignmentContent {
  ok: true
  paragraphs: string[]
  truncated: boolean
}

/** 契约表单入参（PUT /api/contracts/{id} body） */
export interface ContractForm {
  assignment_type: '报告类' | '编程类'
  severity: '宽松' | '适中' | '严格'
  base_score: number
  topic_keywords: string[]
  extra_requirements: string
}

/** 维度增/降权项（LLM 合并产出，dimension_overrides 元素） */
export interface DimensionOverride {
  dimension: string
  action: 'increase' | 'decrease' | 'add' | 'remove' | string
  /** 权重变化幅度/说明，LLM 输出可能缺省 */
  delta?: number | string
  reason?: string
  [key: string]: unknown
}

/** 评分维度规格（dimensions 元素：合并后各维度权重与评分要点） */
export interface DimensionSpec {
  name: string
  weight: number
  criteria: string
}

/** 契约（GET/PUT /api/contracts/{id} 响应，含 ok:true 合并字段） */
export interface Contract extends ContractForm {
  ok: true
  batch_id: number
  merged_policy: string
  dimension_overrides: DimensionOverride[]
  /** 评分维度表；旧数据/后端未配置时可能缺失或为空数组（前端需回退） */
  dimensions: DimensionSpec[]
  confirmed_by_teacher: boolean
}

/** 批改失败清单元素（progress.failures，planner fixed.py 写入 {sid, error}） */
export interface ProgressFailure {
  sid: string
  error: string
}

/** 进度轮询响应 GET /api/batches/{id}/progress */
export interface Progress {
  ok: true
  status: BatchStatus
  done: number
  total: number
  current_sid: string | null
  failures: ProgressFailure[]
  /** 批次级失败原因（mark_batch_failed 写入 snapshot['error']；无记录时 null/缺省） */
  error?: string | null
}

/** 结果页行：GET /api/batches/{id}/results 元素（FR-19 展示口径） */
export type GradeStatus = 'done' | 'failed' | 'pending' | string

export interface ResultRow {
  grade_id: number
  student_id: number
  sid: string
  name: string
  final_score: number | null
  machine_score: number | null
  base_only: boolean
  doc_status: string | null
  abnormal_notes: string[]
  comment: string | null
  score_basis: string | null
  status: GradeStatus
  error_message: string | null
}

/** 改分响应 PATCH /api/grades/{grade_id} */
export interface GradePatchResult {
  ok: true
  grade_id: number
  machine_score: number | null
  final_score: number
  comment: string | null
  revision_id: number
}

/** 复核清单行：GET /api/batches/{id}/review 元素（FR-21） */
export interface ReviewItem {
  grade_id: number
  sid: string
  name: string
  final_score: number | null
  machine_score: number | null
  doc_status: string | null
  abnormal_notes: string[]
  review_reason: string
  status: GradeStatus
  error_message: string | null
}

/** 预览内嵌图：GET /api/grades/{id}/preview 的 images 元素（P-022） */
export interface PreviewImage {
  name: string
  url: string
}

/**
 * 作业预览：GET /api/grades/{grade_id}/preview（P-022）。
 * text = 同一解析管线重放得到的全文（响应上限 60000 字符）；text_len 为全文真实长度；
 * images 只列 parse 阶段已落盘的内嵌图（不含 Word 排版渲染，渲染由下载承担）。
 */
export interface GradePreview {
  ok: true
  grade_id: number
  sid: string
  name: string
  file_name: string
  ext: string
  text: string
  text_len: number
  truncated: boolean
  parse_note: string | null
  doc_status: string | null
  images: PreviewImage[]
}

/** 对账三分组：GET /api/batches/{id}/reconciliation（FR-06/07） */
export interface ReconciliationEntry {
  sid: string
  name: string
  /** 仅 extra 组带：提交来源文件名 basename */
  file?: string
}

export interface Reconciliation {
  ok: true
  batch_id: number
  present: ReconciliationEntry[]
  missing: ReconciliationEntry[]
  extra: ReconciliationEntry[]
}

/** 统计报表：GET /api/batches/{id}/stats（FR-23） */
export interface Stats {
  ok: true
  batch_id: number
  batch_name: string
  submitted: number
  missing: number
  total_students: number
  scored_count: number
  max: number | null
  min: number | null
  avg: number | null
  /** 五段分布：0-59 / 60-69 / 70-79 / 80-89 / 90-100 → 人数 */
  score_dist: Record<string, number>
  abnormal_by_status: Record<string, number>
  pending_review: number
}

/** 上传响应（POST /api/uploads/*）：roster 额外带 roster_id */
export interface UploadResult {
  ok: true
  batch_id: number
  file: string
  size: number | null
  roster_id?: number
}

/** 单材料删除响应（DELETE /api/uploads/{batch_id}/{kind}） */
export interface DeleteMaterialResult {
  ok: true
  batch_id: number
  kind: 'assignment' | 'submissions' | 'roster' | string
  removed: boolean
}

/** 名单预览：GET /api/rosters/{id}（FR-05） */
export interface RosterPreview {
  ok: true
  roster_id: number
  batch_id: number
  total: number
  students: { sid: string; name: string }[]
}

/** 建批次门闩响应：POST /api/batches */
export interface CreateBatchResult {
  ok: true
  batch_id: number
  status: BatchStatus | string
}

/** 后端统一错误体（{"ok":false,"code","message"}，AppError 口径） */
export interface ApiErrorBody {
  ok: false
  code: string
  message: string
}

// ======================================================================
// 雨课堂链路（v0.2.0；形状按 backend app/routers/yuketang.py + 集成层模型核对）
// ======================================================================

/** 雨课堂连接状态机（auth.get_state_snapshot 四态） */
export type YuketangSessionState = 'disconnected' | 'connecting' | 'connected' | 'failed'

/** 连接状态快照：GET /api/yuketang/session（零凭证字段回传） */
export interface YuketangSession {
  ok: true
  state: YuketangSessionState
  /** connecting 态才有：官方登录页二维码 base64 png（中转浏览器尚未截到时为 null/缺省） */
  qr_image?: string | null
  connected_at: string | null
  wx_user_id: number | null
  failed_reason: string | null
}

/** POST /api/yuketang/connect 响应（发起扫码中转） */
export interface YuketangConnectResult {
  ok: true
  state: YuketangSessionState
}

/** 班级行（GET /api/yuketang/classes 的 courses[].classrooms[] 元素） */
export interface YuketangClassroom {
  id: number
  name: string
  /** 雨课堂学期码（如 202601） */
  term: number | null
  students_count: number | null
  course_id: number | null
}

/** 课程行（GET /api/yuketang/classes 的 courses[] 元素，含班级树） */
export interface YuketangCourse {
  id: number
  name: string
  classrooms: YuketangClassroom[]
}

/** 试卷行（GET /api/yuketang/classes/{id}/exams 的 exams[] 元素，teach_log type=5 过滤） */
export interface YuketangExam {
  id: number
  courseware_id: number | null
  title: string | null
  create_time: string | null
  finished: number | null
  unfinished: number | null
  total_score: number | null
  problem_count: number | null
  is_single_paper: boolean | number | null
  /** 截止时间（未设置为空字符串 ''） */
  deadline: string | null
}

/** 主观题行（GET /api/yuketang/exams/{id} 的 problems[] 元素） */
export interface YuketangProblem {
  index: number
  ai_corrected_count: number | null
  ai_can_correct_count: number | null
  content: {
    ProblemID: number
    Type: string | null
    /** 考题 HTML（试卷页通过无权限 sandbox iframe 隔离渲染） */
    Body: string | null
  }
}

/** 主观题提交名单行（GET /api/yuketang/exams/{id} 的 user_list[] 元素；score=-1 未批改） */
export interface YuketangSubjectUser {
  user_id: number
  name: string
  number: string | null
  /** detail 聚合从 stats_user 回填；摘要形态无对应行时为 null */
  department_name: string | null
  tradition_class_name: string | null
  submit_time: string | null
  score: number | null
  rid: number | null
  status: number | null
  anomaly_status: number | null
  count_words: number | null
  count_picture: number | null
}

/** 考试详情聚合：GET /api/yuketang/exams/{exam_id}?classroom_id=（只读） */
export interface YuketangExamDetail {
  ok: true
  exam_id: number
  classroom_id: number
  problems: YuketangProblem[]
  /** 题目列表降级说明（正常时为空字符串） */
  problems_note: string
  /** 学生提交名单（第一主观题；无主观题/取数失败为空数组） */
  user_list: YuketangSubjectUser[]
  /** user_list 降级说明（正常时为空字符串） */
  user_list_note: string
  /** stats 摘要（结构未实测，宽松透传；后端取数失败时为 {error, message}） */
  stats_basic: Record<string, unknown>
  stats_user: Record<string, unknown>
}

/** 单场可批改判定行（全班批量判定 results[] 元素；exam_id 口径 = courseware_id ?? 活动 id） */
export interface YuketangGradableItem {
  exam_id: number
  gradable: boolean
  subjective_count: number
}

/**
 * 全班考试可批改批量判定：GET /api/yuketang/classes/{classroom_id}/exams/gradable（P-043）。
 * 后端逐场串行调 subj_problem_list（0.3s 间隔），一次返回全班结果；
 * 单场失败降级为 gradable=false 不炸整体；后端进程内缓存 TTL 10 分钟，force=1 强刷。
 */
export interface YuketangExamsGradable {
  ok: true
  results: YuketangGradableItem[]
}

/**
 * 试卷预览轻端点：GET /api/yuketang/exams/{exam_id}/paper?classroom_id=（P-042）。
 * 后端只发 1 个雨课堂请求（subj_problem_list），不跑全班 stats 分页；
 * 无主观题考试雨课堂 500 时降级为 200 + 空数组 + note（不抛错）。
 */
export interface YuketangExamPaper {
  ok: true
  exam_id: number
  problems: YuketangProblem[]
  /** 无主观题降级说明（正常响应缺省） */
  note?: string
}

/** 导入发起响应：POST /api/yuketang/import（body {classroom_id, exam_id} → {batch_id}） */
export interface YuketangImportStart {
  ok: true
  batch_id: number
  status: BatchStatus | string
}

/**
 * 导入进度轮询：GET /api/yuketang/import/{batch_id}/progress。
 * importing/parsing 阶段回 phase/imported/total/detail；parse 完成转既有
 * done/total/current_sid/failures 形态；error 为批次级失败原因。
 */
export interface YuketangImportProgress {
  ok: true
  status: BatchStatus | string
  phase: string | null
  imported: number
  total: number
  /** 当前正在下载的学生姓名（importing 阶段） */
  detail: string | null
  done: number
  current_sid: string | null
  failures: ProgressFailure[]
  error?: string | null
}
