/**
 * 成绩与作业文件端点层（architecture.md §5.1）。
 */
import { downloadFile, get, patch } from './client'
import type { GradePatchResult, GradePreview } from './types'

/** 改分入参（至少给一项；后端 400 score_out_of_range 兜底） */
export interface GradePatchIn {
  new_score?: number
  new_comment?: string
}

/** PATCH /api/grades/{grade_id}：人工改分/评语（FR-20，不覆盖机器分） */
export function patchGrade(
  gradeId: string | number,
  body: GradePatchIn,
): Promise<GradePatchResult> {
  return patch<GradePatchResult>(`/api/grades/${gradeId}`, body)
}

/**
 * GET /api/grades/{grade_id}/submission-file：下载该生作业原文件。
 * preferDisposition=true：后端 RFC 5987 头给出雨课堂原文件名。
 */
export async function downloadSubmissionFile(
  gradeId: string | number,
  fallbackName: string,
): Promise<void> {
  await downloadFile(`/api/grades/${gradeId}/submission-file`, fallbackName, true)
}

/**
 * GET /api/grades/{grade_id}/preview：站内只读预览（P-022）。
 * 返回模型实际看到的内容（同一解析管线重放的全文字符串 + 已落盘内嵌图清单），
 * 页面禁止自行拼 URL/直连 fetch，统一走本端点层。
 */
export function getGradePreview(gradeId: string | number): Promise<GradePreview> {
  return get<GradePreview>(`/api/grades/${gradeId}/preview`)
}

/**
 * 内嵌图地址：GET /api/grades/{grade_id}/media/{filename}（P-022）。
 * 文件名可能含中文/#/@/-，必须逐段 encodeURIComponent（# 不编码会截断 URL）。
 */
export function gradeMediaUrl(gradeId: string | number, name: string): string {
  return `/api/grades/${gradeId}/media/${encodeURIComponent(name)}`
}
