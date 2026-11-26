/**
 * 批次端点层（architecture.md §5.1）：每个后端端点一个强类型函数。
 * 页面禁止手拼 `/api/...` 字符串；URL 与响应解包只在本文件出现。
 */
import { del, downloadFile, get, patch, post } from './client'
import type {
  AssignmentContent,
  Batch,
  BatchDetail,
  BatchStatus,
  CreateBatchResult,
  Progress,
  Reconciliation,
  ResultRow,
  ReviewItem,
  Stats,
} from './types'

/** GET /api/batches：批次列表（可选状态过滤） */
export async function getBatchList(status?: BatchStatus): Promise<Batch[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  const data = await get<{ ok: true; batches: Batch[] }>(`/api/batches${query}`)
  return data.batches
}

/** GET /api/batches/{id}：批次概览（名称/状态/三材料） */
export function getBatch(id: string | number): Promise<BatchDetail> {
  return get<BatchDetail>(`/api/batches/${id}`)
}

/** GET /api/batches/{id}/assignment-content：作业要求 DOCX 纯文本段落 */
export function getBatchAssignmentContent(id: string | number): Promise<AssignmentContent> {
  return get<AssignmentContent>(`/api/batches/${id}/assignment-content`)
}

/** PATCH /api/batches/{id}：重命名（后端空/超长名回 400 invalid_batch_name） */
export function renameBatch(id: string | number, name: string): Promise<void> {
  return patch<{ ok: true }>(`/api/batches/${id}`, { name }).then(() => undefined)
}

/** DELETE /api/batches/{id}：删除批次（running 后端回 409） */
export function deleteBatch(id: string | number): Promise<void> {
  return del<{ ok: true }>(`/api/batches/${id}`).then(() => undefined)
}

/** POST /api/batches：建批次门闩（三材料齐备才放行） */
export function createBatch(batchId: number): Promise<CreateBatchResult> {
  return post<CreateBatchResult>('/api/batches', { batch_id: batchId })
}

/** GET /api/batches/{id}/progress：进度轮询（FR-11/12/13） */
export function getProgress(id: string | number): Promise<Progress> {
  return get<Progress>(`/api/batches/${id}/progress`)
}

/** POST /api/batches/{id}/start：发起批改（契约未确认 403；已在跑 409） */
export function startBatch(
  id: string | number,
): Promise<{ batch_id: number; status: BatchStatus }> {
  return post<{ ok: true; batch_id: number; status: BatchStatus }>(
    `/api/batches/${id}/start`,
  )
}

/** GET /api/batches/{id}/results：结果列表（FR-19） */
export async function getResults(id: string | number): Promise<ResultRow[]> {
  const data = await get<{ ok: true; results: ResultRow[] }>(`/api/batches/${id}/results`)
  return data.results
}

/** GET /api/batches/{id}/review：复核清单（FR-21） */
export async function getReview(id: string | number): Promise<ReviewItem[]> {
  const data = await get<{ ok: true; review: ReviewItem[] }>(`/api/batches/${id}/review`)
  return data.review
}

/** GET /api/batches/{id}/stats：统计报表（FR-23） */
export function getStats(id: string | number): Promise<Stats> {
  return get<Stats>(`/api/batches/${id}/stats`)
}

/** GET /api/batches/{id}/reconciliation：对账三分组（FR-06/07） */
export function getReconciliation(id: string | number): Promise<Reconciliation> {
  return get<Reconciliation>(`/api/batches/${id}/reconciliation`)
}

/**
 * GET /api/batches/{id}/export.xlsx：导出成绩簿（FR-22）。
 * 文件名模板统一在此（原 ResultsPage/StatsPage 各写一份）；
 * preferDisposition=true：优先取后端 RFC 5987 响应头的正式文件名。
 */
export async function exportBatchXlsx(
  id: string | number,
  batchName?: string | null,
): Promise<void> {
  const filename = `批改结果-${batchName ?? `批次${id}`}.xlsx`
  await downloadFile(`/api/batches/${id}/export.xlsx`, filename, true)
}
