/**
 * 页 3 批改进度页（frontend-design.md §4）：
 * - POST start（Modal.confirm）→ hooks/usePolling 轮询 GET progress
 *   （卸载 clearInterval 由 hook 内部统一负责，§3 红线不放松）；
 * - Progress 总进度 + Statistic（完成/失败）→ ProTable 学生状态 Tag +
 *   失败独立卡（error_message Typography.Text(danger)）→
 *   done 时 Result(success) + CTA 去改分/去统计；
 * - 页内 Tab 展示对账三分组（GET reconciliation：present/missing/extra 三列）；
 * - 403 contract_not_confirmed → 引导跳契约页；409 → message.warning。
 */
import { useEffect, useRef, useState } from 'react'
import {
  Alert,
  App as AntdApp,
  Button,
  Empty,
  Progress,
  Result,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { ArrowRightOutlined, ReloadOutlined } from '@ant-design/icons'
import { useNavigate, useParams } from 'react-router-dom'
import StepBar from '../components/StepBar'
import { getProgress, getReconciliation, startBatch } from '../api/batches'
import { usePolling, DEFAULT_POLL_INTERVAL_MS } from '../hooks/usePolling'
import { ErrorCode } from '../shared/constants'
import { errText, isApiErrorCode } from '../shared/errorMessage'
import type {
  Progress as ProgressData,
  ProgressFailure,
  Reconciliation,
  ReconciliationEntry,
} from '../api/types'

// 学生行：progress 只有 failures 明细，全量名单走对账接口拼装展示
interface StudentRow {
  sid: string
  name: string
  status: 'success' | 'processing' | 'error'
  error?: string
}

/** 对账分组小表格列（present/missing/extra 共用列结构） */
function reconColumns(extraFile: boolean): ColumnsType<ReconciliationEntry> {
  const cols: ColumnsType<ReconciliationEntry> = [
    { title: '学号', dataIndex: 'sid', width: 160 },
    { title: '姓名', dataIndex: 'name' },
  ]
  if (extraFile) {
    cols.push({ title: '来源文件', dataIndex: 'file' })
  }
  return cols
}

export default function ProgressPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { message, modal } = AntdApp.useApp()

  const [progress, setProgress] = useState<ProgressData | null>(null)
  const [recon, setRecon] = useState<Reconciliation | null>(null)
  const [starting, setStarting] = useState(false)
  const [startError, setStartError] = useState<string | null>(null)
  // 403 contract_not_confirmed：引导跳契约页
  const [needContract, setNeedContract] = useState(false)

  // 首个 tick 是否已收尾（成功或失败都算）。原实现的两段错误口径：
  // 首帧失败 → startError 红字；此后（手动刷新/轮询中）失败 → message 提示。
  // 用 ref 保留该分界，避免把失败文案改道（纯重构行为零变更）。
  const firstTickDoneRef = useRef(false)

  /**
   * 轮询（A4）：原实现有两条启动路径——startPolling（stop → 拉一次 → setInterval）
   * 与首进 effect 自己 setInterval（漏 stopPolling 前置、首拉与 pollOnce 重复、
   * 拉到非 running 不停表）；2000 毫秒硬编码三处。现统一由 usePolling 承载：
   * - 取数经端点层 getProgress；非 running 自停；失败自停（防请求风暴）；
   * - 卸载 clearInterval 由 hook 内部统一负责（§3 红线不放松）；
   * - autoStartOnMount：进入页面即拉首帧，若批次已在跑则继续轮询（接管语义）。
   */
  const { start: startPolling, refresh: refreshProgress } = usePolling(
    () => getProgress(id),
    {
      autoStartOnMount: true,
      shouldContinue: (data) => data.status === 'running',
      onData: (data) => {
        firstTickDoneRef.current = true
        setProgress(data)
      },
      onError: (err) => {
        // 首次取数失败 → 红字（原首进 effect 的 catch 口径）；
        // 之后的失败（手动「刷新」或轮询中）→ message（原 pollOnce 口径）。
        if (firstTickDoneRef.current) {
          message.error(errText(err, '进度获取失败'))
        } else {
          firstTickDoneRef.current = true
          setStartError(errText(err, '进度获取失败'))
        }
      },
    },
  )

  // 进入页面拉对账（一次；失败不阻塞主流程，Tab 内空态兜底）
  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await getReconciliation(id)
        if (!cancelled) setRecon(data)
      } catch {
        // 对账失败不阻塞主流程（Tab 内空态兜底）
      }
    })()
    return () => {
      cancelled = true
    }
  }, [id])

  /** 发起批改：Modal.confirm → POST start → 开始轮询 */
  const handleStart = () => {
    modal.confirm({
      title:
        status === 'done' || status === 'failed'
          ? '重新批改（全量重跑）？'
          : '发起批改？',
      content:
        status === 'done'
          ? '将清空现有全部评分（含人工改分记录）并逐个重新调用大模型评分，耗时与人数相关；批改中不可删除批次。'
          : status === 'failed'
            ? '上次批改失败，将重置进度与旧评分并全量重跑全部学生，耗时与人数相关；批改中不可删除批次。'
            : '将对全部学生逐个调用大模型评分，耗时与人数相关；批改中不可删除批次。',
      okText: status === 'done' || status === 'failed' ? '重新批改' : '开始批改',
      cancelText: '取消',
      onOk: async () => {
        setStarting(true)
        setStartError(null)
        setNeedContract(false)
        try {
          await startBatch(id)
          message.success('批改已开始')
          startPolling()
        } catch (err) {
          // 错误码判定走编译期受保护的 isApiErrorCode（消灭 `as Error & {code?}` 逃逸断言）
          if (isApiErrorCode(err, ErrorCode.contractNotConfirmed)) {
            // 403：契约未确认 → 引导跳契约页
            setNeedContract(true)
          } else if (isApiErrorCode(err, ErrorCode.batchAlreadyRunning)) {
            // 409：已在跑 → 警告并直接接管轮询
            message.warning('批次已在批改中，已为你接管进度')
            startPolling()
          } else {
            setStartError(errText(err, '发起批改失败'))
          }
        } finally {
          setStarting(false)
        }
      },
    })
  }

  // 学生状态表数据源：progress.total/done/failures + current_sid
  const rows: StudentRow[] = (() => {
    if (!progress) return []
    const failureMap = new Map(progress.failures.map((f) => [f.sid, f.error]))
    const list: StudentRow[] = []
    // 失败行（有明细）
    for (const f of progress.failures) {
      list.push({ sid: f.sid, name: '-', status: 'error', error: f.error })
    }
    // 当前正在批改的（排队展示）
    if (progress.current_sid && progress.status === 'running') {
      list.push({ sid: progress.current_sid, name: '-', status: 'processing' })
    }
    // 已完成的（done 数减去 failures 数；明细姓名从对账数据回填）
    const doneCount = Math.max(progress.done - progress.failures.length, 0)
    const reconPresent = recon?.present ?? []
    // 失败行与进行中行用学号去重后，已完成的从已交名单顺序取前 N 个补齐
    const shownSids = new Set(list.map((r) => r.sid))
    let added = 0
    for (const p of reconPresent) {
      if (added >= doneCount) break
      if (shownSids.has(p.sid) || failureMap.has(p.sid)) continue
      list.push({ sid: p.sid, name: p.name, status: 'success' })
      added += 1
    }
    return list
  })()

  const studentColumns: ColumnsType<StudentRow> = [
    { title: '学号', dataIndex: 'sid', width: 160 },
    { title: '姓名', dataIndex: 'name', width: 120 },
    {
      title: '状态',
      dataIndex: 'status',
      width: 120,
      render: (s: StudentRow['status']) =>
        s === 'success' ? (
          <Tag color="success">已批</Tag>
        ) : s === 'processing' ? (
          <Tag color="processing">批改中</Tag>
        ) : (
          <Tag color="error">失败</Tag>
        ),
    },
    {
      title: '失败原因',
      dataIndex: 'error',
      render: (e?: string) =>
        e ? <Typography.Text type="danger">{e}</Typography.Text> : '-',
    },
  ]

  const failureColumns: ColumnsType<ProgressFailure> = [
    { title: '学号', dataIndex: 'sid', width: 160 },
    {
      title: '错误信息',
      dataIndex: 'error',
      render: (e: string) => <Typography.Text type="danger">{e}</Typography.Text>,
    },
  ]

  // —— 主视图分态 ——
  const status = progress?.status
  const isRunning = status === 'running'
  const isDone = status === 'done'
  const isFailed = status === 'failed'
  const pct =
    progress && progress.total > 0
      ? Math.round((progress.done / progress.total) * 100)
      : 0

  return (
    <PageContainer header={{ title: '批改进度' }}>
      <StepBar batchId={id} current="progress" status={progress?.status ?? null} />

      {/* 403 契约未确认引导（AC：异常路径可见） */}
      {needContract ? (
        <Result
          status="warning"
          title="契约尚未确认"
          subTitle="请先到契约配置页生成并确认评分契约，再发起批改。"
          extra={
            <Button type="primary" onClick={() => navigate(`/batches/${id}/contract`)}>
              去契约配置
            </Button>
          }
        />
      ) : (
        <>
          {/* 顶部：总进度 + 完成失败计数 */}
          <ProCard style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 48, flexWrap: 'wrap' }}>
              <Progress
                type="circle"
                percent={pct}
                status={status === 'failed' ? 'exception' : isDone ? 'success' : 'active'}
              />
              <Space size={48}>
                <Statistic title="已完成" value={progress?.done ?? 0} suffix={`/ ${progress?.total ?? 0}`} />
                <Statistic
                  title="失败"
                  value={progress?.failures.length ?? 0}
                  valueStyle={progress && progress.failures.length > 0 ? { color: '#cf1322' } : undefined}
                />
                <Statistic
                  title="当前学生"
                  value={progress?.current_sid ?? '-'}
                  valueStyle={{ fontSize: 18 }}
                />
              </Space>
              <Space>
                {isRunning ? (
                  <Tag color="processing">
                    批改进行中（每 {DEFAULT_POLL_INTERVAL_MS / 1000} 秒自动刷新）
                  </Tag>
                ) : null}
                {!isRunning ? (
                  <Button
                    type="primary"
                    loading={starting}
                    onClick={handleStart}
                    danger={isDone || isFailed}
                  >
                    {status === 'interrupted'
                      ? '继续批改（重新发起）'
                      : isDone
                        ? '重新批改（全量重跑，覆盖现有结果）'
                        : isFailed
                          ? '重新批改（全量重跑）'
                          : '开始批改'}
                  </Button>
                ) : null}
                <Button icon={<ReloadOutlined />} onClick={() => void refreshProgress()}>
                  刷新
                </Button>
              </Space>
            </div>
            {isFailed ? (
              <Alert
                type="error"
                showIcon
                message="批次批改失败"
                description={progress?.error || '未记录失败原因，可直接重新批改'}
                style={{ marginTop: 16 }}
              />
            ) : null}
            {startError ? (
              <Typography.Paragraph type="danger" style={{ marginTop: 12 }}>
                {startError}
              </Typography.Paragraph>
            ) : null}
          </ProCard>

          {/* 终态：done → Result + CTA */}
          {isDone ? (
            <Result
              status="success"
              title="批改完成"
              subTitle={
                progress?.failures.length
                  ? `全部学生已处理，其中 ${progress.failures.length} 名失败，请到复核清单处理。`
                  : '全部学生批改完成，可前往改分或查看统计。'
              }
              extra={[
                <Button
                  key="results"
                  type="primary"
                  icon={<ArrowRightOutlined />}
                  onClick={() => navigate(`/batches/${id}/results`)}
                >
                  去改分
                </Button>,
                <Button key="stats" onClick={() => navigate(`/batches/${id}/stats`)}>
                  去统计
                </Button>,
              ]}
            />
          ) : null}

          {/* 失败独立卡（error_message 红字，§4） */}
          {progress && progress.failures.length > 0 ? (
            <ProCard title="失败学生" style={{ marginBottom: 16 }}>
              <Table<ProgressFailure>
                rowKey="sid"
                columns={failureColumns}
                dataSource={progress.failures}
                pagination={false}
                size="small"
              />
            </ProCard>
          ) : null}

          {/* 学生状态 + 对账三分组 Tab */}
          <Tabs
            items={[
              {
                key: 'students',
                label: '批改状态',
                children: rows.length ? (
                  <Table<StudentRow>
                    rowKey={(r) => `${r.sid}-${r.status}`}
                    columns={studentColumns}
                    dataSource={rows}
                    pagination={{ pageSize: 10 }}
                    size="small"
                    loading={isRunning && !progress}
                  />
                ) : (
                  <Empty description={progress ? '尚未开始批改' : '加载中…'} />
                ),
              },
              {
                key: 'recon',
                label: '对账（已交/缺交/名单外）',
                children: recon ? (
                  <ProCard gutter={16} style={{ background: 'transparent' }}>
                    <ProCard
                      colSpan={{ md: 24, lg: 8 }}
                      title={`已交（${recon.present.length}）`}
                      headerBordered
                    >
                      <Table<ReconciliationEntry>
                        rowKey="sid"
                        columns={reconColumns(false)}
                        dataSource={recon.present}
                        pagination={recon.present.length > 10 ? { pageSize: 10 } : false}
                        size="small"
                      />
                    </ProCard>
                    <ProCard
                      colSpan={{ md: 24, lg: 8 }}
                      title={`缺交（${recon.missing.length}）`}
                      headerBordered
                    >
                      <Table<ReconciliationEntry>
                        rowKey="sid"
                        columns={reconColumns(false)}
                        dataSource={recon.missing}
                        pagination={recon.missing.length > 10 ? { pageSize: 10 } : false}
                        size="small"
                      />
                    </ProCard>
                    <ProCard
                      colSpan={{ md: 24, lg: 8 }}
                      title={`名单外提交（${recon.extra.length}）`}
                      headerBordered
                    >
                      <Table<ReconciliationEntry>
                        rowKey={(r) => `${r.sid}-${r.file ?? ''}`}
                        columns={reconColumns(true)}
                        dataSource={recon.extra}
                        pagination={recon.extra.length > 10 ? { pageSize: 10 } : false}
                        size="small"
                      />
                    </ProCard>
                  </ProCard>
                ) : (
                  <Empty description="对账数据未就绪（需先上传提交包与花名册）" />
                ),
              },
            ]}
          />
        </>
      )}
    </PageContainer>
  )
}
