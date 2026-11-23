/**
 * 页 4 结果改分页（frontend-design.md §4）：
 * ProTable——分数列 sorter、base_only 行 rowClassName 整行高亮（warning 浅底）、
 * 状态 Tag 四色（正常绿/异常橙/失败红/已人工改分蓝）、
 * 改分 ModalForm（trigger=行内 link；new_score 0-100 前端先拦 + 后端 400 兜底、
 * new_comment；展示机器分供对照）；复核清单 Tab（GET review）；
 * 顶部 Statistic 快照（复用 GET stats 的 max/min/avg）；
 * 改分成功后表格 reload；导出按钮常驻。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  App as AntdApp,
  Button,
  Empty,
  Image,
  Modal,
  Space,
  Spin,
  Statistic,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  ModalForm,
  PageContainer,
  ProCard,
  ProFormDigit,
  ProFormTextArea,
  ProTable,
} from '@ant-design/pro-components'
import type { ActionType, ProColumns } from '@ant-design/pro-components'
import { DownloadOutlined, EditOutlined } from '@ant-design/icons'
import { useParams } from 'react-router-dom'
import './ResultsPage.css'
import StepBar from '../components/StepBar'
import { exportBatchXlsx, getResults, getReview, getStats } from '../api/batches'
import {
  downloadSubmissionFile,
  getGradePreview,
  gradeMediaUrl,
  patchGrade,
} from '../api/grades'
import { useBatchStatus } from '../hooks/useBatchStatus'
import { errText } from '../shared/errorMessage'
import type { GradePreview, ResultRow, ReviewItem, Stats } from '../api/types'

/** 结果行状态 → 四色 Tag（§4：正常绿/异常橙/失败红/已人工改分蓝） */
function gradeTag(row: ResultRow) {
  if (row.status === 'failed') return <Tag color="error">批改失败</Tag>
  if (
    row.machine_score !== null &&
    row.final_score !== null &&
    row.machine_score !== row.final_score
  )
    return <Tag color="blue">已人工改分</Tag>
  // 异常判定（2026-11-19 修正）：以 base_only 为权威标记——score_one 代码侧兜底
  // 保证 doc_status 非正常 ⇒ base_only=True；abnormal_notes（解析备注/判定留痕）
  // 非空也计异常。不用 doc_status !== '正常' 判——后端正常态是语义名
  // （报告+仓库(未核验)/有报告 等），与字面 '正常' 永不相等，曾致全员误标「异常」。
  if (row.base_only || row.abnormal_notes.length > 0)
    return <Tag color="orange">异常</Tag>
  if (row.status === 'done') return <Tag color="success">正常</Tag>
  return <Tag>{row.status}</Tag>
}

/** base_only 整行浅黄高亮（FR-19「仅得基础分的行整行高亮」）——样式见 ResultsPage.css */
const BASE_ONLY_ROW_CLASS = 'base-only-row'

export default function ResultsPage() {
  const { id = '' } = useParams()
  const { message } = AntdApp.useApp()
  const actionRef = useRef<ActionType | undefined>(undefined)

  // 顶部 Statistic 快照（复用 stats 的 max/min/avg/待复核）
  const [stats, setStats] = useState<Stats | null>(null)
  const [statsLoading, setStatsLoading] = useState(true)
  const [exporting, setExporting] = useState(false)

  // 复核清单数据源（Tab 懒加载：首次切到 review Tab 再拉）
  const [review, setReview] = useState<ReviewItem[] | null>(null)
  const [reviewLoading, setReviewLoading] = useState(false)
  const [activeTab, setActiveTab] = useState('results')

  // 批次状态（StepBar done 全步可点判定用；失败静默——见 hooks/useBatchStatus）
  const { status: batchStatus } = useBatchStatus(id)

  // 改分 ModalForm 当前编辑行（null=关闭）
  const [editing, setEditing] = useState<ResultRow | null>(null)

  // 复核清单预览 Modal（P-022）：只读拉取模型实际看到的内容；关闭即清状态
  const [previewing, setPreviewing] = useState<ReviewItem | null>(null)
  const [previewData, setPreviewData] = useState<GradePreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)
  // 请求序号：关闭后到达的迟到响应不得回填（关闭即清状态）
  const previewSeqRef = useRef(0)

  const loadStats = useCallback(async () => {
    setStatsLoading(true)
    try {
      const data = await getStats(id)
      setStats(data)
    } catch (err) {
      // 快照失败不阻塞结果表（如批次尚未批改完），仅提示
      message.error(errText(err, '统计快照加载失败'))
    } finally {
      setStatsLoading(false)
    }
  }, [id, message])

  const loadReview = useCallback(async () => {
    setReviewLoading(true)
    try {
      const data = await getReview(id)
      setReview(data)
    } catch (err) {
      message.error(errText(err, '加载复核清单失败'))
      setReview([])
    } finally {
      setReviewLoading(false)
    }
  }, [id, message])

  useEffect(() => {
    void loadStats()
  }, [loadStats])

  // 切到复核 Tab 时拉取（每次切入都刷新，保证改分/复批后最新）
  const handleTabChange = (key: string) => {
    setActiveTab(key)
    if (key === 'review') void loadReview()
  }

  /** 改分提交：前端先拦 0-100，后端 400 兜底（score_out_of_range 中文透出） */
  const submitGrade = async (values: { new_score?: number; new_comment?: string }) => {
    if (!editing) return false
    if (values.new_score !== undefined && values.new_score !== null) {
      const s = values.new_score
      if (!Number.isInteger(s) || s < 0 || s > 100) {
        message.error('成绩须为 0-100 的整数')
        return false
      }
    }
    try {
      const body: { new_score?: number; new_comment?: string } = {}
      if (values.new_score !== undefined && values.new_score !== null)
        body.new_score = values.new_score
      if (values.new_comment !== undefined && values.new_comment !== null)
        body.new_comment = values.new_comment
      await patchGrade(editing.grade_id, body)
      message.success('改分已保存（原机器分留痕可见）')
      actionRef.current?.reload() // 改分成功后表格 reload
      void loadStats() // 快照同步刷新
      return true
    } catch (err) {
      // 后端 400 score_out_of_range 等，直接透出中文 message
      message.error(errText(err, '改分失败'))
      return false
    }
  }

  /** 打开预览：拉取只读预览数据（失败在 Modal 内显示 errText，不阻塞列表） */
  const openPreview = async (row: ReviewItem) => {
    const seq = previewSeqRef.current + 1
    previewSeqRef.current = seq
    setPreviewing(row)
    setPreviewData(null)
    setPreviewError(null)
    setPreviewLoading(true)
    try {
      const data = await getGradePreview(row.grade_id)
      if (previewSeqRef.current === seq) setPreviewData(data)
    } catch (err) {
      if (previewSeqRef.current === seq) setPreviewError(errText(err, '预览加载失败'))
    } finally {
      if (previewSeqRef.current === seq) setPreviewLoading(false)
    }
  }

  /** 关闭预览并清空全部状态（含防迟到响应回填） */
  const closePreview = () => {
    previewSeqRef.current += 1
    setPreviewing(null)
    setPreviewData(null)
    setPreviewError(null)
    setPreviewLoading(false)
  }

  /** 下载作业原文件（复核行与批改结果行共用同一端点层函数） */
  const handleDownload = async (r: ReviewItem) => {
    try {
      await downloadSubmissionFile(r.grade_id, `${r.sid}-${r.name}`)
      message.success('作业文件已开始下载')
    } catch (err) {
      message.error(errText(err, '下载失败'))
    }
  }

  /** 结果表列定义（FR-19：学号/姓名/成绩/评分依据/评语/文档情况/异常标注） */
  const columns: ProColumns<ResultRow>[] = [
    { title: '学号', dataIndex: 'sid', width: 120 },
    { title: '姓名', dataIndex: 'name', width: 100 },
    {
      title: '成绩',
      dataIndex: 'final_score',
      width: 110,
      sorter: (a, b) => (a.final_score ?? -1) - (b.final_score ?? -1),
      render: (_, r) =>
        r.final_score === null ? '-' : <Typography.Text strong>{r.final_score}</Typography.Text>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (_, r) => gradeTag(r),
    },
    {
      title: '机器分',
      dataIndex: 'machine_score',
      width: 90,
      render: (_, r) => (r.machine_score === null ? '-' : r.machine_score),
    },
    {
      title: '文档情况',
      dataIndex: 'doc_status',
      width: 110,
      render: (_, r) => r.doc_status ?? '-',
    },
    {
      title: '异常标注',
      dataIndex: 'abnormal_notes',
      width: 150,
      render: (_, r) =>
        r.abnormal_notes.length > 0 ? (
          <Space size={4} wrap>
            {r.abnormal_notes.map((n) => (
              <Tag key={n} color="orange">
                {n}
              </Tag>
            ))}
          </Space>
        ) : (
          '-'
        ),
    },
    {
      title: '评分依据',
      dataIndex: 'score_basis',
      width: 200,
      render: (_, r) => (
        <Tooltip title={r.score_basis}>
          <Typography.Paragraph style={{ marginBottom: 0 }} ellipsis={{ rows: 2 }}>
            {r.score_basis ?? '-'}
          </Typography.Paragraph>
        </Tooltip>
      ),
    },
    {
      title: '评语',
      dataIndex: 'comment',
      width: 200,
      render: (_, r) => (
        <Tooltip title={r.comment}>
          <Typography.Paragraph style={{ marginBottom: 0 }} ellipsis={{ rows: 2 }}>
            {r.comment ?? '-'}
          </Typography.Paragraph>
        </Tooltip>
      ),
    },
    {
      title: '操作',
      valueType: 'option',
      width: 90,
      fixed: 'right',
      render: (_, r) => [
        r.status === 'failed' ? (
          <Typography.Text key="edit" type="secondary">
            失败不可改
          </Typography.Text>
        ) : (
          <a key="edit" onClick={() => setEditing(r)}>
            <EditOutlined /> 改分
          </a>
        ),
        // 下载作业原文件（2026-11-19 用户反馈：复核时需对照原作业；
        // preferDisposition=true 用后端 Content-Disposition 的雨课堂原文件名；
        // 404 submission_file_missing 交由 message 透出——见 api/grades.downloadSubmissionFile）
        <a
          key="download"
          onClick={async () => {
            try {
              await downloadSubmissionFile(r.grade_id, `${r.sid}-${r.name}`)
              message.success('作业文件已开始下载')
            } catch (err) {
              message.error(errText(err, '下载失败'))
            }
          }}
        >
          <DownloadOutlined /> 下载作业
        </a>,
      ],
    },
  ]

  /** 复核清单列（FR-21：异常标注或批改失败集中列出） */
  const reviewColumns: ColumnsType<ReviewItem> = [
    { title: '学号', dataIndex: 'sid', width: 130 },
    { title: '姓名', dataIndex: 'name', width: 100 },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (s: ReviewItem['status']) =>
        s === 'failed' ? <Tag color="error">批改失败</Tag> : <Tag color="orange">异常</Tag>,
    },
    { title: '复核原因', dataIndex: 'review_reason', width: 220 },
    {
      title: '失败原因/异常详情',
      dataIndex: 'error_message',
      render: (_, r) =>
        r.error_message ? (
          <Typography.Text type="danger">{r.error_message}</Typography.Text>
        ) : (
          r.abnormal_notes.join('、') || '-'
        ),
    },
    {
      title: '成绩',
      dataIndex: 'final_score',
      width: 90,
      render: (_, r) => r.final_score ?? '-',
    },
    {
      title: '操作',
      width: 120,
      render: (_, r) => (
        <Space size={8}>
          <a key="preview" onClick={() => void openPreview(r)}>
            预览
          </a>
          <a key="download" onClick={() => void handleDownload(r)}>
            <DownloadOutlined /> 下载
          </a>
        </Space>
      ),
    },
  ]

  /** 导出 xlsx（blob 下载，§3 二进制约定；文件名模板与 preferDisposition 收在端点层） */
  const handleExport = async () => {
    setExporting(true)
    try {
      await exportBatchXlsx(id, stats?.batch_name)
      message.success('已开始下载')
    } catch (err) {
      message.error(errText(err, '导出失败'))
    } finally {
      setExporting(false)
    }
  }

  return (
    <PageContainer
      header={{
        title: '结果与改分',
        extra: [
          <Button
            key="export"
            type="primary"
            icon={<DownloadOutlined />}
            loading={exporting}
            onClick={() => void handleExport()}
          >
            导出 Excel
          </Button>,
        ],
      }}
    >
      <StepBar batchId={id} current="results" status={batchStatus} />

      {/* 顶部 Statistic 快照（复用 GET stats：max/min/avg/待复核） */}
      <ProCard style={{ marginBottom: 16 }}>
        {statsLoading ? (
          <Spin />
        ) : (
          <Space size={64} wrap>
            <Statistic title="最高分" value={stats?.max ?? '-'} />
            <Statistic title="最低分" value={stats?.min ?? '-'} />
            <Statistic title="均分" value={stats?.avg ?? '-'} />
            <Statistic
              title="待复核"
              value={stats?.pending_review ?? 0}
              valueStyle={stats && stats.pending_review > 0 ? { color: '#fa8c16' } : undefined}
            />
            <Statistic title="已批人数" value={stats?.scored_count ?? 0} />
          </Space>
        )}
      </ProCard>

      <Tabs activeKey={activeTab} onChange={handleTabChange} items={[
        {
          key: 'results',
          label: '批改结果',
          children: (
            <ProTable<ResultRow>
              rowKey="grade_id"
              actionRef={actionRef}
              columns={columns}
              search={false}
              scroll={{ x: 1200 }}
              options={{ density: true, reload: true }}
              request={async () => {
                try {
                  const data = await getResults(id)
                  return { data, success: true }
                } catch (err) {
                  message.error(errText(err, '加载结果失败'))
                  return { data: [], success: false }
                }
              }}
              // base_only 整行高亮（warning 浅底）
              rowClassName={(r) => (r.base_only ? BASE_ONLY_ROW_CLASS : '')}
              pagination={{ pageSize: 10 }}
              locale={{ emptyText: '暂无批改结果，请先发起批改' }}
            />
          ),
        },
        {
          key: 'review',
          label: '复核清单',
          children: reviewLoading ? (
            <Spin style={{ display: 'block', margin: '60px auto' }} />
          ) : review && review.length > 0 ? (
            <Table<ReviewItem>
              rowKey="grade_id"
              columns={reviewColumns}
              dataSource={review}
              pagination={{ pageSize: 10 }}
              size="small"
            />
          ) : (
            <Empty description="暂无待复核项（异常标注或批改失败的学生会集中在此）" />
          ),
        },
      ]} />

      {/* 改分 ModalForm：行内「改分」link 设置 editing → 受控 open */}
      <ModalForm<{ new_score?: number; new_comment?: string }>
        title={`改分 — ${editing?.name ?? ''}（${editing?.sid ?? ''}）`}
        width={520}
        open={editing !== null}
        modalProps={{ onCancel: () => setEditing(null), destroyOnHidden: true }}
        onOpenChange={(open) => {
          if (!open) setEditing(null)
        }}
        onFinish={submitGrade}
        initialValues={{ new_score: editing?.final_score ?? undefined }}
      >
        {editing ? (
          <Typography.Paragraph type="secondary">
            机器分：<Typography.Text strong>{editing.machine_score ?? '-'}</Typography.Text>
            ；人工改分即时生效并留痕（导出取人工分）。
          </Typography.Paragraph>
        ) : null}
        <ProFormDigit
          name="new_score"
          label="新成绩"
          min={0}
          max={100}
          fieldProps={{ precision: 0 }}
          rules={[
            { required: true, message: '请输入 0-100 的成绩' },
            {
              // 前端先拦 0-100（后端 400 兜底）
              validator: (_: unknown, v: number | undefined) =>
                v === undefined || v === null || (v >= 0 && v <= 100)
                  ? Promise.resolve()
                  : Promise.reject(new Error('成绩须在 0-100 之间')),
            },
          ]}
        />
        <ProFormTextArea
          name="new_comment"
          label="评语"
          fieldProps={{ rows: 3 }}
          placeholder="修改评语（选填；留空则保留原评语）"
        />
      </ModalForm>

      {/* 作业预览 Modal（P-022，自定义只读）：模型实际看到的全文 + 已落盘内嵌图。
          不做 Word 排版渲染（那是「下载」的职责）；footer=null 关闭即清状态 */}
      <Modal
        title={`${previewing?.sid ?? ''} ${previewing?.name ?? ''} · 作业预览`}
        open={previewing !== null}
        width={880}
        footer={null}
        onCancel={closePreview}
        destroyOnHidden
      >
        {previewLoading ? (
          <Spin style={{ display: 'block', margin: '60px auto' }} />
        ) : previewError ? (
          <Typography.Text type="danger">{previewError}</Typography.Text>
        ) : previewData ? (
          <>
            <Space size={16} wrap style={{ marginBottom: 12 }}>
              <Typography.Text>文件名：{previewData.file_name}</Typography.Text>
              <Typography.Text>格式：{previewData.ext || '-'}</Typography.Text>
              <Typography.Text>正文长度：{previewData.text_len} 字</Typography.Text>
              {previewData.parse_note ? (
                <Typography.Text style={{ color: '#fa8c16' }}>
                  解析备注：{previewData.parse_note}
                </Typography.Text>
              ) : null}
              <Typography.Text>文档判定：{previewData.doc_status ?? '-'}</Typography.Text>
            </Space>
            <div
              style={{
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                overflow: 'auto',
                maxHeight: '55vh',
                background: '#fafafa',
                border: '1px solid #f0f0f0',
                borderRadius: 6,
                padding: 12,
                fontSize: 13,
                lineHeight: 1.7,
              }}
            >
              {previewData.text || '（无正文）'}
            </div>
            {previewData.truncated ? (
              <Typography.Text type="warning" style={{ display: 'block', marginTop: 8 }}>
                正文过长已截断，完整内容请下载原文件
              </Typography.Text>
            ) : null}
            {previewData.images.length > 0 ? (
              <div style={{ marginTop: 16 }}>
                <Typography.Text strong>
                  内嵌图片（{previewData.images.length}）
                </Typography.Text>
                {/* 缩略图点击放大；src 统一走 gradeMediaUrl（文件名含中文/#/@ 需编码） */}
                <Image.PreviewGroup>
                  <Space wrap size={12} style={{ marginTop: 8 }}>
                    {previewData.images.map((img) => (
                      <Image
                        key={img.name}
                        src={gradeMediaUrl(previewData.grade_id, img.name)}
                        alt={img.name}
                        width={140}
                        style={{
                          objectFit: 'contain',
                          background: '#fafafa',
                          border: '1px solid #f0f0f0',
                          borderRadius: 4,
                        }}
                      />
                    ))}
                  </Space>
                </Image.PreviewGroup>
              </div>
            ) : null}
          </>
        ) : null}
      </Modal>
    </PageContainer>
  )
}
