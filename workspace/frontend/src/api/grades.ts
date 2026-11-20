/**
 * 成绩与作业文件端点层（architecture.md §5.1）。
 */
import { downloadFile, patch } from './client'
import type { GradePatchResult } from './types'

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
