/**
 * 长江雨课堂链路页（v0.2.0 delta FR-V020-02~06，architecture §3；单页三段 + 导入第四态）：
 * 1. 连接段：GET /session 快照分态——未连接（连接按钮）/ connecting（二维码轮询）/
 *    connected（连接时间 + 断开）/ failed（原因 + 重试）。轮询照 ProgressPage 模板走
 *    usePolling（shouldContinue=connecting、onError 停表，卸载清理在 hook 内）。
 * 2. 班级段：GET /classes 课程卡片 → 班级行两级（班级名/学期/人数；视觉模仿长江雨课堂
 *    教师端 familiar 形态；选中描边色走 theme token，不散落色值）。
 * 3. 考试段：选中班级 GET exams → 试卷列表（名称/发布/截止/完成与未完成/满分）；
 *    点行开抽屉看详情（GET exam，严格只读：题目列表 + 提交统计）→「批改」。
 * 4. 导入第四态：POST /import → usePolling GET import/{batch}/progress →
 *    批次回 pending 后 navigate 契约页；failed/interrupted 显示原因 + 重试。
 * 错误统一 errText；会话失效（yuketang_session_expired）给「重新扫码连接」自救路径
 * （AC-V020-02：失效提示重新连接而非报错栈）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Empty,
  Image,
  Progress,
  Row,
  Skeleton,
  Space,
  Spin,
  Statistic,
  Table,
  Tag,
  Typography,
  theme,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import {
  CheckCircleFilled,
  DisconnectOutlined,
  QrcodeOutlined,
  ReloadOutlined,
  RightOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import { useNavigate } from 'react-router-dom'
import {
  connectYuketang,
  disconnectYuketang,
  getYuketangClasses,
  getYuketangExamDetail,
  getYuketangExams,
  getYuketangImportProgress,
  getYuketangSession,
  startYuketangImport,
} from '../api/yuketang'
import { usePolling, DEFAULT_POLL_INTERVAL_MS } from '../hooks/usePolling'
import { ErrorCode } from '../shared/constants'
import { errText, isApiErrorCode } from '../shared/errorMessage'
import type {
  YuketangClassroom,
  YuketangCourse,
  YuketangExam,
  YuketangExamDetail,
  YuketangImportProgress,
  YuketangSession,
} from '../api/types'

/** 考题 HTML → 纯文本（后端 importer.html_to_text 的展示用轻量版；DOMParser 不执行脚本） */
function htmlToText(html: string | null | undefined): string {
  if (!html) return ''
  const withBreaks = html
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|tr|h[1-6])>/gi, '\n')
  const doc = new DOMParser().parseFromString(withBreaks, 'text/html')
  return (doc.body.textContent ?? '')
    .replace(/\u00a0/g, ' ')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join('\n')
}

/** 时间展示：可解析的日期串格式化，其余原样透出（长江雨课堂字段格式不假设） */
function fmtDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const d = dayjs(value)
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm') : value
}

/** 会话失效判定（AC-V020-02：失效必须给「重新扫码连接」入口） */
function needsReconnect(err: unknown): boolean {
  return isApiErrorCode(err, ErrorCode.yuketangSessionExpired)
}

/**
 * 详情抽屉的统计摘要（stats_basic/stats_user 结构未实测 → 宽松防御渲染）：
 * 基本类型键逐对展示；stats_user 的 score_distribution（段:人数）展开；
 * 后端降级（{error, message}）或空数据给「暂不可用/暂无数据」，不让抽屉打不开。
 */
function StatsSummary({ title, data }: { title: string; data: Record<string, unknown> }) {
  if (typeof data.error === 'string') {
    return (
      <Typography.Text type="secondary">
        {title}暂不可用：{String(data.message ?? data.error)}
      </Typography.Text>
    )
  }
  const items: { key: string; label: string; children: string }[] = []
  for (const [key, value] of Object.entries(data)) {
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      items.push({ key, label: key, children: String(value) })
    } else if (key === 'score_distribution' && typeof value === 'object' && value !== null) {
      for (const [seg, count] of Object.entries(value as Record<string, unknown>)) {
        if (typeof count === 'number' || typeof count === 'string') {
          items.push({ key: `dist-${seg}`, label: `${seg} 分`, children: `${count} 人` })
        }
      }
    }
  }
  if (items.length === 0) {
    return <Typography.Text type="secondary">{title}暂无数据</Typography.Text>
  }
  return <Descriptions size="small" column={3} title={title} items={items} />
}

/**
 * 导入第四态视图：usePolling GET import/{batch}/progress。
 * - running（importing/parsing）→ 进度条 + 已拉取 x/N（detail）；
 * - 批次回 pending → onData 内跳契约页（FR-V020-06：完成后直达契约）；
 * - failed/interrupted → Alert 原因 + 重新导入（failed 批次不挡重试，后端新建批次）。
 * key=batchId：重试成功换新批次号即整体重挂载，进度视图零残留。
 */
function ImportProgressView({
  batchId,
  examTitle,
  onFinish,
  onBack,
  onRetry,
}: {
  batchId: number
  examTitle: string | null
  onFinish: () => void
  onBack: () => void
  onRetry: () => Promise<boolean>
}) {
  const { message } = AntdApp.useApp()
  const [progress, setProgress] = useState<YuketangImportProgress | null>(null)
  const [pollError, setPollError] = useState<string | null>(null)
  const [retrying, setRetrying] = useState(false)

  const { refresh: refreshProgress } = usePolling(() => getYuketangImportProgress(batchId), {
    autoStartOnMount: true,
    shouldContinue: (d) => d.status === 'running',
    onData: (d) => {
      setProgress(d)
      if (d.status === 'pending') {
        message.success('导入完成，三材料已就绪')
        onFinish()
      }
    },
    onError: (err) => setPollError(errText(err, '导入进度获取失败')),
  })

  const handleRetry = async () => {
    setRetrying(true)
    const ok = await onRetry()
    if (!ok) setRetrying(false) // 成功时父组件换 batchId 重挂载本视图，无需复位
  }

  const status = progress?.status
  const phase = progress?.phase ?? null
  const imported = progress?.imported ?? 0
  const total = progress?.total ?? 0
  const isFailed = status === 'failed' || status === 'interrupted'
  const pct =
    phase === 'parsing' ? 100 : phase === 'importing' && total > 0 ? Math.round((imported / total) * 100) : 0

  return (
    <PageContainer header={{ title: '长江雨课堂导入进度', onBack: onBack }}>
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
                <Button size="small" type="primary" loading={retrying} onClick={() => void handleRetry()}>
                  重新导入
                </Button>
                <Button size="small" onClick={onBack}>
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

/** 导入第四态的页内状态（batch_id + 重试所需 classroom/exam 上下文） */
interface ImportingState {
  batchId: number
  classroomId: number
  examId: number
  examTitle: string | null
}

export default function YuketangPage() {
  const navigate = useNavigate()
  const { message, modal } = AntdApp.useApp()
  const { token } = theme.useToken()

  // —— 连接段 ——
  const [session, setSession] = useState<YuketangSession | null>(null)
  const [sessionError, setSessionError] = useState<string | null>(null)
  const [connecting, setConnecting] = useState(false)
  const [reconnecting, setReconnecting] = useState(false)

  // —— 班级段 ——
  const [courses, setCourses] = useState<YuketangCourse[] | null>(null)
  const [coursesLoading, setCoursesLoading] = useState(false)
  const [coursesError, setCoursesError] = useState<string | null>(null)
  const [coursesReconnect, setCoursesReconnect] = useState(false)
  const [selectedClassroom, setSelectedClassroom] = useState<YuketangClassroom | null>(null)

  // —— 考试段 ——
  const [exams, setExams] = useState<YuketangExam[] | null>(null)
  const [examsLoading, setExamsLoading] = useState(false)
  const [examsError, setExamsError] = useState<string | null>(null)
  const [examsReconnect, setExamsReconnect] = useState(false)
  const [detailExam, setDetailExam] = useState<YuketangExam | null>(null)
  const [detail, setDetail] = useState<YuketangExamDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)

  // —— 导入第四态 ——
  const [importing, setImporting] = useState<ImportingState | null>(null)

  /**
   * 连接状态轮询（照 ProgressPage 模板）：进页先拉一次快照（覆盖服务重启后
   * 仍连接 / 上次 connecting 进行中两种接管场景）；仅 connecting 挂表。
   */
  const { start: startSessionPolling } = usePolling(getYuketangSession, {
    autoStartOnMount: true,
    shouldContinue: (s) => s.state === 'connecting',
    onData: (s) => {
      setSessionError(null)
      setSession(s)
    },
    onError: (err) => setSessionError(errText(err, '连接状态获取失败')),
  })

  const loadCourses = useCallback(() => {
    setCoursesLoading(true)
    setCoursesError(null)
    setCoursesReconnect(false)
    getYuketangClasses()
      .then((data) => setCourses(data))
      .catch((err) => {
        setCourses(null)
        setCoursesError(errText(err, '课程班级加载失败'))
        setCoursesReconnect(needsReconnect(err))
      })
      .finally(() => setCoursesLoading(false))
  }, [])

  // 已连接才拉班级树；离开 connected 态清空班级/考试选中（断开即失效）
  useEffect(() => {
    if (session?.state === 'connected') {
      loadCourses()
    } else {
      setCourses(null)
      setCoursesError(null)
      setCoursesReconnect(false)
      setSelectedClassroom(null)
      setExams(null)
      setExamsError(null)
      setExamsReconnect(false)
    }
  }, [session?.state, loadCourses])

  const loadExams = useCallback((classroomId: number) => {
    setExamsLoading(true)
    setExamsError(null)
    setExamsReconnect(false)
    getYuketangExams(classroomId)
      .then((data) => setExams(data))
      .catch((err) => {
        setExams(null)
        setExamsError(errText(err, '考试列表加载失败'))
        setExamsReconnect(needsReconnect(err))
      })
      .finally(() => setExamsLoading(false))
  }, [])

  const handleSelectClassroom = (room: YuketangClassroom) => {
    setSelectedClassroom(room)
    setExams(null)
    loadExams(room.id)
  }

  /** 连接长江雨课堂（POST connect → 置 connecting 占位 → 轮询取二维码等状态翻转） */
  const handleConnect = () => {
    setConnecting(true)
    setSessionError(null)
    connectYuketang()
      .then(() => {
        setSession((prev) =>
          prev
            ? { ...prev, state: 'connecting', qr_image: null, failed_reason: null, connected_at: null }
            : {
                ok: true,
                state: 'connecting',
                qr_image: null,
                connected_at: null,
                wx_user_id: null,
                failed_reason: null,
              },
        )
        startSessionPolling()
      })
      .catch((err) => {
        if (
          isApiErrorCode(err, ErrorCode.yuketangAlreadyConnected) ||
          isApiErrorCode(err, ErrorCode.yuketangConnecting)
        ) {
          // 409 冲突门：其实已连接/连接中 → 拉快照校正界面，不打断流程
          message.warning(errText(err, '长江雨课堂已在连接中，已为你校正状态'))
          startSessionPolling()
        } else {
          message.error(errText(err, '发起连接失败'))
        }
      })
      .finally(() => setConnecting(false))
  }

  /** 断开连接（DELETE，二次确认；依赖长江雨课堂的班级/考试段随之清空） */
  const handleDisconnect = () => {
    modal.confirm({
      title: '断开长江雨课堂连接？',
      content: '将清除已保存的登录凭证，后续长江雨课堂导入需重新扫码连接。',
      okText: '断开连接',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await disconnectYuketang()
          setSession({
            ok: true,
            state: 'disconnected',
            connected_at: null,
            wx_user_id: null,
            failed_reason: null,
          })
          message.success('已断开连接')
        } catch (err) {
          message.error(errText(err, '断开连接失败'))
        }
      },
    })
  }

  /** 会话失效自救：清旧凭证 → 重新发起扫码 → 接管轮询（AC-V020-02 明确提示路径） */
  const handleReconnect = () => {
    setReconnecting(true)
    disconnectYuketang()
      .then(() => connectYuketang())
      .then(() => {
        setSession((prev) =>
          prev ? { ...prev, state: 'connecting', qr_image: null, failed_reason: null } : prev,
        )
        startSessionPolling()
      })
      .catch((err) => message.error(errText(err, '重新连接失败')))
      .finally(() => setReconnecting(false))
  }

  const loadDetail = (exam: YuketangExam, classroomId: number) => {
    setDetailLoading(true)
    setDetailError(null)
    setDetail(null)
    getYuketangExamDetail(exam.id, classroomId)
      .then((data) => setDetail(data))
      .catch((err) => setDetailError(errText(err, '考试详情加载失败')))
      .finally(() => setDetailLoading(false))
  }

  const openDetail = (exam: YuketangExam) => {
    if (!selectedClassroom) return
    setDetailExam(exam)
    loadDetail(exam, selectedClassroom.id)
  }

  /** 发起导入（抽屉「批改」与失败重试共用）：POST import → 第四态视图承接 */
  const startImport = async (
    classroomId: number,
    examId: number,
    examTitle: string | null,
  ): Promise<boolean> => {
    try {
      const res = await startYuketangImport(classroomId, examId)
      message.success('导入已开始')
      setImporting({ batchId: res.batch_id, classroomId, examId, examTitle })
      return true
    } catch (err) {
      if (isApiErrorCode(err, ErrorCode.yuketangImportExists)) {
        // 防重复门（FR-V020-06：重复导入明确提示，不静默生成重复批次）
        modal.warning({
          title: '不能重复导入',
          content: `${errText(err, '该考试已存在导入批次')}。可前往批次列表查看既有批次；若是失败批次，删除后即可重新导入。`,
          okText: '去批次列表',
          cancelText: '关闭',
          onOk: () => navigate('/batches'),
        })
      } else if (isApiErrorCode(err, ErrorCode.yuketangImportRunning)) {
        message.warning(errText(err, '已有导入任务进行中，请稍候再发起'))
      } else {
        message.error(errText(err, '发起导入失败'))
      }
      return false
    }
  }

  /** 抽屉「批改」：确认后 POST import（导入前对长江雨课堂全程只读，AC-V020-04） */
  const handleGrade = () => {
    if (!detailExam || !selectedClassroom) return
    const title = detailExam.title ?? `考试${detailExam.id}`
    modal.confirm({
      title: '发起长江雨课堂导入？',
      content: `将为「${title}」自动生成三材料并创建批次：逐生下载提交附件，耗时与人数相关；导入完成后进入契约配置页。`,
      okText: '开始导入',
      cancelText: '取消',
      onOk: async () => {
        const ok = await startImport(selectedClassroom.id, detailExam.id, detailExam.title)
        if (ok) setDetailExam(null) // 关抽屉，页面切入导入第四态
      },
    })
  }

  const examColumns: ColumnsType<YuketangExam> = [
    {
      title: '考试名称',
      dataIndex: 'title',
      render: (_, record) => (
        <a onClick={() => openDetail(record)}>{record.title ?? `考试${record.id}`}</a>
      ),
    },
    {
      title: '发布时间',
      dataIndex: 'create_time',
      width: 150,
      render: (v: string | null) => fmtDateTime(v),
    },
    {
      title: '截止时间',
      dataIndex: 'deadline',
      width: 150,
      render: (v: string | null) => (v ? fmtDateTime(v) : '未设置'),
    },
    {
      title: '已完成',
      dataIndex: 'finished',
      width: 90,
      align: 'right',
      render: (v: number | null) => v ?? '-',
    },
    {
      title: '未完成',
      dataIndex: 'unfinished',
      width: 90,
      align: 'right',
      render: (v: number | null) => v ?? '-',
    },
    {
      title: '满分',
      dataIndex: 'total_score',
      width: 80,
      align: 'right',
      render: (v: number | null) => v ?? '-',
    },
    {
      title: '操作',
      width: 80,
      render: (_, record) => <a onClick={() => openDetail(record)}>详情</a>,
    },
  ]

  // —— 导入第四态独占整页（三段暂歇；返回/完成即回到既有状态） ——
  if (importing !== null) {
    return (
      <ImportProgressView
        key={importing.batchId}
        batchId={importing.batchId}
        examTitle={importing.examTitle}
        onFinish={() => navigate(`/batches/${importing.batchId}/contract`)}
        onBack={() => setImporting(null)}
        onRetry={() => startImport(importing.classroomId, importing.examId, importing.examTitle)}
      />
    )
  }

  return (
    <PageContainer header={{ title: '长江雨课堂导入' }}>
      {/* —— 连接段 —— */}
      <ProCard
        title="长江雨课堂连接"
        headerBordered
        style={{ marginBottom: 16 }}
        extra={
          session?.state === 'connected' ? (
            <Tag color="success">已连接</Tag>
          ) : session?.state === 'connecting' ? (
            <Tag color="processing">等待扫码确认</Tag>
          ) : undefined
        }
      >
        {sessionError ? (
          <Alert
            type="error"
            showIcon
            message={sessionError}
            action={
              <Button size="small" onClick={() => startSessionPolling()}>
                重试
              </Button>
            }
          />
        ) : session === null ? (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin />
            <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
              加载连接状态…
            </Typography.Paragraph>
          </div>
        ) : session.state === 'connecting' ? (
          <div style={{ textAlign: 'center', padding: 8 }}>
            {session.qr_image ? (
              <Image
                width={220}
                src={`data:image/png;base64,${session.qr_image}`}
                preview={false}
                alt="长江雨课堂登录二维码"
              />
            ) : (
              <div style={{ padding: 40 }}>
                <Spin />
              </div>
            )}
            <Typography.Paragraph style={{ marginTop: 12, marginBottom: 4 }}>
              请使用微信或雨课堂 APP 扫码并确认登录（长江雨课堂 · 三峡大学）
            </Typography.Paragraph>
            <Typography.Text type="secondary">
              扫码成功后自动进入下一步（每 {DEFAULT_POLL_INTERVAL_MS / 1000} 秒自动刷新连接状态）
            </Typography.Text>
          </div>
        ) : session.state === 'connected' ? (
          <Space size={16} wrap>
            <Typography.Text>
              已连接
              {session.connected_at
                ? `（连接时间：${dayjs(session.connected_at).format('YYYY-MM-DD HH:mm:ss')}）`
                : ''}
            </Typography.Text>
            <Button danger icon={<DisconnectOutlined />} onClick={handleDisconnect}>
              断开连接
            </Button>
          </Space>
        ) : session.state === 'failed' ? (
          <Alert
            type="error"
            showIcon
            message="长江雨课堂连接失败"
            description={session.failed_reason || '未知原因'}
            action={
              <Button size="small" type="primary" loading={connecting} onClick={handleConnect}>
                重试连接
              </Button>
            }
          />
        ) : (
          <Empty description="尚未连接长江雨课堂">
            <Button
              type="primary"
              icon={<QrcodeOutlined />}
              loading={connecting}
              onClick={handleConnect}
            >
              连接长江雨课堂
            </Button>
          </Empty>
        )}
      </ProCard>

      {/* —— 班级段（已连接才显示；课程卡片 → 班级行，视觉模仿长江雨课堂教师端） —— */}
      {session?.state === 'connected' ? (
        <ProCard
          title="选择班级"
          headerBordered
          style={{ marginBottom: 16 }}
          extra={
            <Button icon={<ReloadOutlined />} onClick={loadCourses}>
              刷新
            </Button>
          }
        >
          {coursesLoading ? (
            <Skeleton active paragraph={{ rows: 3 }} />
          ) : coursesError ? (
            <Alert
              type="error"
              showIcon
              message={coursesError}
              action={
                <Space>
                  <Button size="small" onClick={loadCourses}>
                    重试
                  </Button>
                  {coursesReconnect ? (
                    <Button
                      size="small"
                      type="primary"
                      loading={reconnecting}
                      onClick={handleReconnect}
                    >
                      重新扫码连接
                    </Button>
                  ) : null}
                </Space>
              }
            />
          ) : courses === null ? (
            <Empty description="暂无课程数据" />
          ) : courses.length === 0 ? (
            <Empty description="长江雨课堂账号下暂无教师课程" />
          ) : (
            <Row gutter={[16, 16]}>
              {courses.map((course) => (
                <Col key={course.id} xs={24} md={12} lg={8}>
                  <Card size="small" title={course.name} styles={{ body: { padding: 12 } }}>
                    {course.classrooms.length === 0 ? (
                      <Typography.Text type="secondary">该课程暂无班级</Typography.Text>
                    ) : (
                      <Space direction="vertical" size={8} style={{ display: 'flex' }}>
                        {course.classrooms.map((room) => {
                          const selected = selectedClassroom?.id === room.id
                          return (
                            <Card
                              key={room.id}
                              size="small"
                              hoverable
                              onClick={() => handleSelectClassroom(room)}
                              style={
                                selected
                                  ? { borderColor: token.colorPrimary, background: token.colorPrimaryBg }
                                  : undefined
                              }
                            >
                              <div
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  justifyContent: 'space-between',
                                  gap: 8,
                                }}
                              >
                                <div>
                                  <Typography.Text strong>{room.name}</Typography.Text>
                                  <br />
                                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                                    学期 {room.term ?? '-'} · {room.students_count ?? 0} 名学生
                                  </Typography.Text>
                                </div>
                                {selected ? (
                                  <CheckCircleFilled
                                    style={{ color: token.colorPrimary, fontSize: 18 }}
                                  />
                                ) : (
                                  <RightOutlined style={{ color: token.colorTextQuaternary }} />
                                )}
                              </div>
                            </Card>
                          )
                        })}
                      </Space>
                    )}
                  </Card>
                </Col>
              ))}
            </Row>
          )}
        </ProCard>
      ) : null}

      {/* —— 考试段（选中班级才显示） —— */}
      {session?.state === 'connected' && selectedClassroom ? (
        <ProCard title={`考试列表 · ${selectedClassroom.name}`} headerBordered>
          {examsLoading ? (
            <Skeleton active paragraph={{ rows: 4 }} />
          ) : examsError ? (
            <Alert
              type="error"
              showIcon
              message={examsError}
              action={
                <Space>
                  <Button size="small" onClick={() => loadExams(selectedClassroom.id)}>
                    重试
                  </Button>
                  {examsReconnect ? (
                    <Button
                      size="small"
                      type="primary"
                      loading={reconnecting}
                      onClick={handleReconnect}
                    >
                      重新扫码连接
                    </Button>
                  ) : null}
                </Space>
              }
            />
          ) : exams === null ? (
            <Empty description="尚未加载考试数据" />
          ) : exams.length === 0 ? (
            <Empty description="该班级暂无试卷类活动（课件类不显示）" />
          ) : (
            <Table<YuketangExam>
              rowKey="id"
              columns={examColumns}
              dataSource={exams}
              pagination={exams.length > 8 ? { pageSize: 8 } : false}
              size="middle"
              onRow={(record) => ({
                onClick: () => openDetail(record),
                style: { cursor: 'pointer' },
              })}
            />
          )}
        </ProCard>
      ) : null}

      {/* —— 考试详情抽屉（严格只读；「批改」才进导入） —— */}
      <Drawer
        title={detailExam ? (detailExam.title ?? `考试${detailExam.id}`) : '考试详情'}
        width={640}
        open={detailExam !== null}
        onClose={() => setDetailExam(null)}
        footer={
          <Space style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button onClick={() => setDetailExam(null)}>关闭</Button>
            <Button
              type="primary"
              disabled={detail !== null && detail.problems.length === 0}
              onClick={handleGrade}
            >
              批改
            </Button>
          </Space>
        }
      >
        {detailLoading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : detailError ? (
          <Alert
            type="error"
            showIcon
            message={detailError}
            action={
              detailExam && selectedClassroom ? (
                <Button
                  size="small"
                  onClick={() => loadDetail(detailExam, selectedClassroom.id)}
                >
                  重试
                </Button>
              ) : undefined
            }
          />
        ) : detail ? (
          <>
            <Descriptions
              size="small"
              column={2}
              items={[
                { key: 'create', label: '发布时间', children: fmtDateTime(detailExam?.create_time) },
                {
                  key: 'deadline',
                  label: '截止时间',
                  children: detailExam?.deadline ? fmtDateTime(detailExam.deadline) : '未设置',
                },
                { key: 'finished', label: '已完成', children: String(detailExam?.finished ?? '-') },
                { key: 'unfinished', label: '未完成', children: String(detailExam?.unfinished ?? '-') },
                { key: 'score', label: '满分', children: String(detailExam?.total_score ?? '-') },
                { key: 'problems', label: '主观题数', children: String(detail.problems.length) },
              ]}
            />

            <Typography.Title level={5} style={{ marginTop: 16 }}>
              考试内容
            </Typography.Title>
            {detail.problems.length > 0 ? (
              detail.problems.map((p) => (
                <Card
                  key={p.content.ProblemID}
                  size="small"
                  title={`第 ${p.index} 题`}
                  style={{ marginBottom: 8 }}
                >
                  <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
                    {htmlToText(p.content.Body) || '（该题无文本内容）'}
                  </Typography.Paragraph>
                </Card>
              ))
            ) : (
              <Alert
                type="warning"
                showIcon
                message="该考试没有主观题，无法导入批改"
                style={{ marginBottom: 8 }}
              />
            )}

            <Typography.Title level={5} style={{ marginTop: 16 }}>
              提交统计
            </Typography.Title>
            <Space direction="vertical" size={8} style={{ display: 'flex' }}>
              <StatsSummary title="统计摘要" data={detail.stats_basic} />
              <StatsSummary title="分数分布" data={detail.stats_user} />
            </Space>

            <Typography.Paragraph type="secondary" style={{ marginTop: 16 }}>
              详情为只读展示；点「批改」之前系统对长江雨课堂零数据改动（全程只读）。
            </Typography.Paragraph>
          </>
        ) : null}
      </Drawer>
    </PageContainer>
  )
}
