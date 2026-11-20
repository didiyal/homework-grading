/**
 * 批次状态拉取（architecture.md §5.1「hooks 层」）：
 * ContractPage / ResultsPage / StatsPage 曾逐字重复同一段 effect
 * （GET /api/batches/{id} → setBatchStatus），收敛于此。
 *
 * 约定：
 * - 失败静默（不弹 toast）——StepBar 退化为仅前序可点（v0.1.0 既有口径）；
 * - 返回 BatchStatus 而非 string，消灭手写状态字面量；
 * - ProgressPage 不用本 hook：它以轮询响应的 progress.status 驱动 StepBar，
 *   数据更新鲜（refactor-plan §C2）。
 */
import { useCallback, useEffect, useState } from 'react'
import { getBatch } from '../api/batches'
import type { BatchStatus } from '../api/types'

export interface UseBatchStatusResult {
  status: BatchStatus | null
  loading: boolean
  reload: () => Promise<void>
}

export function useBatchStatus(
  batchId: string | number | null | undefined,
): UseBatchStatusResult {
  const [status, setStatus] = useState<BatchStatus | null>(null)
  const [loading, setLoading] = useState(false)

  const reload = useCallback(async () => {
    if (batchId === null || batchId === undefined || batchId === '') return
    setLoading(true)
    try {
      const data = await getBatch(batchId)
      setStatus(data.status)
    } catch {
      // 忽略：StepBar 退化为仅前序可点（不改主流程）
    } finally {
      setLoading(false)
    }
  }, [batchId])

  useEffect(() => {
    void reload()
  }, [reload])

  return { status, loading, reload }
}
