/**
 * 雨课堂·导入进度页（v0.2.0 分页重构：/yuketang/import/:batch_id）。
 * 原 ImportProgressView 逻辑原样搬移为独立页（batch_id 自路由参数）：
 * - usePolling GET import/{batch}/progress（shouldContinue=running、onError 停表，
 *   卸载清理在 hook 内）：running → 进度条 + 已拉取 x/N（detail）；
 * - 批次回 pending → navigate 契约页（FR-V020-06：完成后直达契约）；
 * - failed/interrupted → Alert 原因 + 重新导入（classroom/exam 上下文经详情页
 *   route state 携带；缺失时仅给返回，防深链误重试）；failed 批次不挡重试，
 *   后端新建批次 → navigate 换 pathname → RoutedPage key 重挂载，进度视图零残留。
 */
import { useState } from 'react'
import { Alert, App as AntdApp, Button, Progress, Space, Statistic, Tag, Typography } from 'antd'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { ReloadOutlined } from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangImportProgress } from '../../api/yuketang'
import { usePolling, DEFAULT_POLL_INTERVAL_MS } from '../../hooks/usePolling'
import { errText } from '../../shared/errorMessage'
import { parseRouteId } from './utils'
import { startImportOrExplain } from './importStart'
import type { YuketangImportProgress } from '../../api/types'

/** 详情页发起导入时经 route state 携带的重试上下文（班级/考试 + 标题展示） */
interface ImportRouteState {
  classroomId?: number
  examId?: number
  examTitle?: string | null
}

export default function ImportProgressPage() {
  const { batch_id: batchIdParam } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const app = AntdApp.useApp()

  const batchId = parseRouteId(batchIdParam)
  const routeState = (location.state as ImportRouteState | null) ?? null
  const classroomId = routeState?.classroomId ?? null
  const examId = routeState?.examId ?? null
  const examTitle = routeState?.examTitle ?? null
  const canRetry = classroomId !== null && examId !== null

  const [progress, setProgress] = useState<YuketangImportProgress | null>(null)
  const [pollError, setPollError] = useState<string | null>(null)
  const [retrying, setRetrying] = useState(false)

  const backToExamList = () => {
    navigate(classroomId !== null ? `/yuketang/classroom/${classroomId}` : '/yuketang')
  }

  const { refresh: refreshProgress } = usePolling(() => {
    if (batchId === null) {
      return Promise.reject(new Error('批次参数无效'))
    }
    return getYuketangImportProgress(batchId)
  }, {
    autoStartOnMount: true,
    shouldContinue: (d) => d.status === 'running',
    onData: (d) => {
      setProgress(d)
      if (d.status === 'pending') {
        app.message.success('导入完成，三材料已就绪')
        if (batchId !== null) navigate(`/batches/${batchId}/contract`)
      }
    },
    onError: (err) => setPollError(errText(err, '导入进度获取失败')),
  })

  /** 重新导入（原 onRetry 迁移）：POST import 新批次 → navigate 换批次号重挂载 */
  const handleRetry = async () => {
    if (classroomId === null || examId === null) return
    setRetrying(true)
    const newBatchId = await startImportOrExplain(classroomId, examId, { ...app, navigate })
    if (newBatchId !== null) {
      navigate(`/yuketang/import/${newBatchId}`, { state: routeState })
    } else {
      setRetrying(false) // 成功时换批次号整体重挂载，无需复位
    }
  }

  const status = progress?.status
  const phase = progress?.phase ?? null
  const imported = progress?.imported ?? 0
  const total = progress?.total ?? 0
  const isFailed = status === 'failed' || status === 'interrupted'
  const pct =
    phase === 'parsing' ? 100 : phase === 'importing' && total > 0 ? Math.round((imported / total) * 100) : 0

  return (
    <PageContainer header={{ title: '长江雨课堂导入进度', onBack: backToExamList }}>
      <ProCard headerBordered>
        <div style={{ display: 'flex', alignItems: 'center', gap: 48, flexWrap: 'wrap' }}>
          <Progress
            type="circle"
            percent={pct}
            status={isFailed ? 'exception' : status === 'pending' ? 'success' : 'active'}
          />
          <Space size={48}>
            <Statistic title="已拉取" value={imported} suffix={`/ ${total}`} />
            <Statistic
              title="当前学生"
              value={progress?.detail ?? (phase === 'parsing' ? '解析入库中' : '-')}
              valueStyle={{ fontSize: 18 }}
            />
          </Space>
          {status === 'running' ? (
            <Tag color="processing">
              {phase === 'parsing' ? '解析入库中' : '导入进行中'}（每{' '}
              {DEFAULT_POLL_INTERVAL_MS / 1000} 秒自动刷新）
            </Tag>
          ) : null}
          <Button icon={<ReloadOutlined />} onClick={() => void refreshProgress()}>
            刷新
          </Button>
        </div>
        {isFailed ? (
          <Alert
            type="error"
            showIcon
            message={status === 'failed' ? '导入失败' : '导入中断'}
            description={progress?.error || '未记录失败原因，可重新导入重试'}
            style={{ marginTop: 16 }}
            action={
              <Space>
                {canRetry ? (
                  <Button size="small" type="primary" loading={retrying} onClick={() => void handleRetry()}>
                    重新导入
                  </Button>
                ) : null}
                <Button size="small" onClick={backToExamList}>
                  返回考试列表
                </Button>
              </Space>
            }
          />
        ) : null}
        {pollError ? (
          <Alert
            type="error"
            showIcon
            message={pollError}
            style={{ marginTop: 16 }}
            action={
              <Button size="small" onClick={() => void refreshProgress()}>
                重试
              </Button>
            }
          />
        ) : null}
        <Typography.Paragraph type="secondary" style={{ marginTop: 16, marginBottom: 0 }}>
          正在为「{examTitle ?? '所选考试'}」自动生成三材料（作业要求 / 花名册 / 提交包）；
          导入完成后将进入契约配置页，后续批改流程与手动上传批次完全一致。
        </Typography.Paragraph>
      </ProCard>
    </PageContainer>
  )
}
