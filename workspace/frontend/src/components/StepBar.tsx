/**
 * 五段流程 Steps 共享组件（frontend-design.md §1/§6）：
 * 上传 → 契约 → 批改 → 改分 → 统计。
 *
 * v2（2026-11-19 用户反馈增强）：
 * - **可点跳转**：前序步骤始终可点；批次 done 时全步可点（含统计导出——
 *   完成批次的五段都算「已到达」）。点击层由 rc-steps 提供（onChange 存在时
 *   container 加 role=button/cursor:pointer），本组件只定「允许跳」的规则；
 * - **完成态标色区分**：finish 步骤标题 = success 色 + 主色图标（与 wait 灰、
 *   process 蓝加粗形成三态色觉区分，用户可辨识「哪些能点」）。
 *   靠 items[].title 传自定义节点实现，不改 antd 全局样式。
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

interface StepBarProps {
  batchId: string | number
  current: FlowStep
  /** 批次状态（pending/running/done/interrupted/failed）——done 时全步可点 */
  status?: string | null
}

export default function StepBar({ batchId, current, status }: StepBarProps) {
  const navigate = useNavigate()
  const idx = STEP_ORDER.indexOf(current)
  const allReached = status === 'done'

  return (
    <Steps
      size="small"
      current={idx}
      onChange={(next) => {
        // 跳转规则：前序步骤可回跳；done 批次全步可点（已完成步骤间自由回看）。
        // 当前步点击被 rc-steps 自然忽略（current !== next 才回调）。
        const reachable = next < idx || (allReached && next !== idx)
        if (reachable) {
          navigate(STEP_PATH[STEP_ORDER[next]](String(batchId)))
        }
      }}
      items={STEP_TITLES.map((title, i) => {
        // 完成态标色区分（2026-11-19）：finish = success 色标题；
        // 当前 = 默认 process 蓝加粗；未到 = 默认灰。
        // 可点步骤（前序或 done 批次）title 用主色，暗示「可点跳转」。
        const isFinish = i < idx
        const isClickable = isFinish || (allReached && i !== idx)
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
