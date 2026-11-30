/**
 * 雨课堂端点层（v0.2.0）：每个后端端点一个强类型函数（batches.ts 同约定）。
 * 页面禁止手拼 `/api/...` 字符串；URL 与响应解包只在本文件出现。
 */
import { del, get, post } from './client'
import type {
  YuketangConnectResult,
  YuketangCourse,
  YuketangExam,
  YuketangExamDetail,
  YuketangExamPaper,
  YuketangExamsGradable,
  YuketangGradableItem,
  YuketangImportProgress,
  YuketangImportStart,
  YuketangSession,
} from './types'

/** GET /api/yuketang/session：连接状态快照（零凭证字段回传） */
export function getYuketangSession(): Promise<YuketangSession> {
  return get<YuketangSession>('/api/yuketang/session')
}

/** POST /api/yuketang/connect：发起扫码中转（已连 409 already_connected / 连接中 409 connecting） */
export function connectYuketang(): Promise<YuketangConnectResult> {
  return post<YuketangConnectResult>('/api/yuketang/connect')
}

/** DELETE /api/yuketang/session：断开连接（清凭证 + 复位状态机） */
export function disconnectYuketang(): Promise<void> {
  return del<{ ok: true; state: string }>('/api/yuketang/session').then(() => undefined)
}

/** GET /api/yuketang/classes：课程班级树（identity=1 教师视角） */
export async function getYuketangClasses(): Promise<YuketangCourse[]> {
  const data = await get<{ ok: true; courses: YuketangCourse[] }>('/api/yuketang/classes')
  return data.courses
}

/** GET /api/yuketang/classes/{classroom_id}/exams：班级下试卷清单（teach_log type=5 过滤）。
 * 成功后顺带写入 sessionStorage（标题装饰性兜底用：详情/试卷页直入时可瞬时显示考试名）。 */
export async function getYuketangExams(classroomId: number): Promise<YuketangExam[]> {
  const data = await get<{ ok: true; classroom_id: number; exams: YuketangExam[] }>(
    `/api/yuketang/classes/${classroomId}/exams`,
  )
  try {
    sessionStorage.setItem(
      `ykt:exams:v1:${classroomId}`,
      JSON.stringify({ fetchedAt: Date.now(), exams: data.exams }),
    )
  } catch {
    /* 隐私模式/配额：缓存不可用不影响主流程 */
  }
  return data.exams
}

/** 同步读取班级考试清单的会话缓存（无缓存/损坏/隐私模式 → null）。 */
export function readCachedYuketangExams(classroomId: number): YuketangExam[] | null {
  try {
    const raw = sessionStorage.getItem(`ykt:exams:v1:${classroomId}`)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { exams?: unknown }
    return Array.isArray(parsed.exams) ? (parsed.exams as YuketangExam[]) : null
  } catch {
    return null
  }
}

/**
 * GET /api/yuketang/exams/{exam_id}?classroom_id=：考试详情聚合（只读 GET，P-044）。
 * 后端进程内 60s 短 TTL 缓存；force=true 追加 &force=1 跳缓存强刷（手动「刷新」按钮）。
 */
export function getYuketangExamDetail(
  examId: number,
  classroomId: number,
  force = false,
): Promise<YuketangExamDetail> {
  const query = `classroom_id=${encodeURIComponent(String(classroomId))}${force ? '&force=1' : ''}`
  return get<YuketangExamDetail>(`/api/yuketang/exams/${examId}?${query}`)
}

/**
 * GET /api/yuketang/classes/{classroom_id}/exams/gradable：全班考试可批改批量判定（P-043）。
 * 一次返回全班 results（后端逐场串行 + 进程内 TTL 缓存）；force=true 带 ?force=1 跳缓存强刷。
 */
export async function getYuketangExamsGradable(
  classroomId: number,
  force = false,
): Promise<YuketangGradableItem[]> {
  const suffix = force ? '?force=1' : ''
  const data = await get<YuketangExamsGradable>(
    `/api/yuketang/classes/${classroomId}/exams/gradable${suffix}`,
  )
  return data.results
}

/**
 * GET /api/yuketang/exams/{exam_id}/paper?classroom_id=：试卷预览轻端点（P-042）。
 * 后端只调 subj_problem_list 1 个雨课堂请求，不跑详情聚合的全班 stats 分页。
 */
export function getYuketangExamPaper(
  examId: number,
  classroomId: number,
): Promise<YuketangExamPaper> {
  return get<YuketangExamPaper>(
    `/api/yuketang/exams/${examId}/paper?classroom_id=${encodeURIComponent(String(classroomId))}`,
  )
}

/** POST /api/yuketang/import：发起雨课堂导入（防重复 409 / 限并发 409）→ {batch_id} */
export function startYuketangImport(
  classroomId: number,
  examId: number,
): Promise<YuketangImportStart> {
  return post<YuketangImportStart>('/api/yuketang/import', {
    classroom_id: classroomId,
    exam_id: examId,
  })
}

/** GET /api/yuketang/import/{batch_id}/progress：导入进度轮询 */
export function getYuketangImportProgress(batchId: number): Promise<YuketangImportProgress> {
  return get<YuketangImportProgress>(`/api/yuketang/import/${batchId}/progress`)
}
