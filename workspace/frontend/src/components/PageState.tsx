/**
 * 页面态容器（architecture.md §5.2「组件层」）：
 * loading / error 的快速返回分支在 UploadPage 与 ContractPage 逐字重复
 * （Spin tip + margin:'80px auto'、PageContainer → 红字 → 重试）。
 *
 * 约定：
 * - `state='loading'`：PageContainer + Spin（spinnerTip 文案由调用方给）；
 * - `state='error'`：PageContainer + children（如 StepBar）+ 红字 + 可选「重试」；
 * - `state='content'`：PageContainer + children（用于「已确认」这类终态壳，
 *   仅收敛 PageContainer + StepBar 的重复开标签）；
 * - 组件不自己发请求：onRetry 由调用方传入（A5 起 ContractPage 的重试改为重新
 *   拉契约，不再 window.location.reload）。
 */
import type { ReactNode } from 'react'
import { Button, Spin, Typography } from 'antd'
import { PageContainer } from '@ant-design/pro-components'

export interface PageStateProps {
  /** PageContainer 标题 */
  title: string
  state: 'loading' | 'error' | 'content'
  /** loading 态 Spin 文案 */
  spinnerTip?: string
  /** error 态红字文案 */
  error?: string | null
  /** 传了才渲染「重试」按钮 */
  onRetry?: () => void
  /** error 态额外内容（如 StepBar）；content 态主体 */
  children?: ReactNode
}

export default function PageState({
  title,
  state,
  spinnerTip,
  error,
  onRetry,
  children,
}: PageStateProps) {
  if (state === 'loading') {
    return (
      <PageContainer header={{ title }}>
        <Spin tip={spinnerTip} style={{ display: 'block', margin: '80px auto' }} />
      </PageContainer>
    )
  }
  if (state === 'content') {
    return <PageContainer header={{ title }}>{children}</PageContainer>
  }
  return (
    <PageContainer header={{ title }}>
      {children}
      <Typography.Paragraph type="danger">{error}</Typography.Paragraph>
      {onRetry ? <Button onClick={onRetry}>重试</Button> : null}
    </PageContainer>
  )
}
