/**
 * 五段流程 Steps 共享组件（frontend-design.md §1/§6）：
 * 上传 → 契约 → 批改 → 改分 → 统计。
 *
 * 可点规则（2026-11-30 用户反馈：步骤条点不动、无法去后续阶段）：
 * - 前序步骤始终可回跳；
 * - running/interrupted 批次：开放到「批改」进度页（看实时进度/中断原因）；
 * - done/failed 批次：全步可点（结果/改分/统计都有数据可看，failed 也能回看失败行）；
 * - pending 批次：仅前序可回跳（后续阶段尚无数据）。
 * 各目标页自身保留数据缺失时的空态/提示，不依赖步骤条拦截。
 */
import { Steps } from 'antd'
import { useNavigate } from 'react-router-dom'

export type FlowStep = 'upload' | 'contract' | 'progress' | 'results' | 'stats'

/** 各阶段序号与路由（batchId 由调用页拼） */
const STEP_ORDER: FlowStep[] = ['upload', 'contract', 'progress', 'results', 'stats']

const STEP_PATH: Record<FlowStep, (id: string) => string> = {
  upload: (id) => `/batches/${id}/upload`,
  contract: (id) => `/batches/${id}/contract`,
  progress: (id) => `/batches/${id}/progress`,
  results: (id) => `/batches/${id}/results`,
  stats: (id) => `/batches/${id}/stats`,
}

const STEP_TITLES = ['上传材料', '契约配置', '批改', '改分', '统计导出']

/** 各批次状态下允许到达的最大步骤序号（前序步骤不受限）。 */
const MAX_REACHED: Record<string, number> = {
  pending: 1,      // 到契约（材料齐即可配契约；未齐时契约页自身有提示）
  running: 2,      // 到批改进度页
  interrupted: 2,
  failed: 4,       // 可回看结果/失败行
  done: 4,
}

interface StepBarProps {
  batchId: string | number
  current: FlowStep
  /** 批次状态（pending/running/done/interrupted/failed） */
  status?: string | null
}

export default function StepBar({ batchId, current, status }: StepBarProps) {
  const navigate = useNavigate()
  const idx = STEP_ORDER.indexOf(current)
  const maxReached = MAX_REACHED[status ?? ''] ?? 1

  return (
    <Steps
      size="small"
      current={idx}
      onChange={(next) => {
        // 前序步骤可回跳；后续步骤不超过该批次状态允许的最大阶段。
        const reachable = next < idx || (next !== idx && next <= maxReached)
        if (reachable) {
          navigate(STEP_PATH[STEP_ORDER[next]](String(batchId)))
        }
      }}
      items={STEP_TITLES.map((title, i) => {
        const isFinish = i < idx
        const isClickable = isFinish || (i !== idx && i <= maxReached)
        return {
          title: isFinish ? (
            <span style={{ color: '#389e0d' }}>{title}</span>
          ) : isClickable ? (
            <span style={{ color: '#2f54eb' }}>{title}</span>
          ) : (
            title
          ),
        }
      })}
      style={{ marginBottom: 24 }}
    />
  )
}

