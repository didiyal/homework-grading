/**
 * 五段流程 Steps 共享组件（frontend-design.md §1/§6）：
 * 上传 → 契约 → 批改 → 改分 → 统计。
 * 已完成阶段可点击回跳；当前阶段高亮不可点。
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

const STEP_ITEMS = [
  { title: '上传材料' },
  { title: '契约配置' },
  { title: '批改' },
  { title: '改分' },
  { title: '统计导出' },
]

interface StepBarProps {
  batchId: string | number
  current: FlowStep
}

export default function StepBar({ batchId, current }: StepBarProps) {
  const navigate = useNavigate()
  const idx = STEP_ORDER.indexOf(current)

  return (
    <Steps
      size="small"
      current={idx}
      items={STEP_ITEMS}
      onChange={(next) => {
        // 只允许回跳到已完成阶段（前序），未到的阶段点了不动——流程未锁死但也不跳步
        if (next < idx) {
          navigate(STEP_PATH[STEP_ORDER[next]](String(batchId)))
        }
      }}
      // 当前之后的步骤显示为可点（onChange 拦截）还是 wait？——AntD onChange 对全部 item 生效，
      // 这里用 style 弱化后续步骤的手型提示
      style={{ marginBottom: 24 }}
    />
  )
}
