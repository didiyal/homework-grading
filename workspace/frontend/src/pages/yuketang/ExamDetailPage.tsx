/**
 * 雨课堂·考试详情页（P-040 一比一仿雨课堂 papersummary 页，取证见
 * docs/development/v0.2.0/yuketang-style-spec.md §6）：
 * 功能逻辑零改动（loadDetail / 考试行兜底匹配 / 批改确认跳转 / 导入跳转原样保留），
 * 只重做呈现层，自上而下三段：
 * - 头部行：返回链接（返回考试列表）+ 考试标题粗体 + 考试时间区间灰字 +
 *   右侧「一键导入」主蓝实心按钮（保留导入确认逻辑与无主观题禁用）；
 * - 两栏白卡（Row/Col 响应式）：左「学生统计」内联 SVG 半圆环仪表盘（中央大数字
 *   N 人 + 已完成考试，弧长按 done/total 比例；图例 进行中/未开始）；右「试卷统计」
 *   平均分大数字 + 分数分布纯 div 柱状图（0-100 每 10 分一段）+ 客观题正确率
 *   进度条 / 主观题数·满分行；平均分/分布全部前端自算（score=-1 未批改不计入）；
 * - 学生表现表（白卡）：搜索框（本地过滤姓名/学号）+ radio 筛选（全部/已提交/
 *   未提交，人数徽标）+ 表格列 排名（得分降序前三名奖牌，无分排后）· 姓名 ·
 *   学号 · 提交时间 · 得分（-1 未批）· 状态（交卷判定用 submit_time 是否为空）。
 * 数据源：detail 聚合端点（P-040 起带 user_list）+ stats_user 宽松字段防御读取。
 * 详情为严格只读：点「一键导入」之前系统对长江雨课堂零数据改动（AC-V020-04）。
 *
 * P-044 缓存（模式同 P-042/P-043）：重聚合端点实测 5-7 秒，整份 detail JSON 存
 * sessionStorage（key=ykt:detail:v1:{classroomId}:{examId}）。进入页面命中缓存→
 * 仪表盘/学生表/题目提示全部立即渲染、零全屏骨架，挂载后仍后台发一次普通请求
 * SWR：回来整体替换并写回；失败时保留缓存内容 + 右上角 message.warning 轻提示。
 * 未命中才走全屏骨架；冷启动失败走全屏错误 + 重试 + 重连自救。标题区「刷新」
 * 按钮带 force=1 强拉（按钮自身 loading，不清已显示内容）。路由 state 带的 exam
 * 仅用于标题/时间兜底，detail 数据一律以后端聚合为准。sessionStorage 损坏或
 * 隐私模式 try/catch 降级纯网络；序号 ref 防换考试/卸载时旧响应乱序覆盖。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import {
  Alert,
  App as AntdApp,
  Badge,
  Button,
  Col,
  Input,
  Progress,
  Radio,
  Row,
  Skeleton,
  Space,
  Table,
  theme,
  Tooltip,
  Typography,
} from 'antd'
import { ArrowLeftOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangExamDetail, getYuketangExams, readCachedYuketangExams } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'
import { fmtDateTime, needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'
import { startImportOrExplain } from './importStart'
import type { YuketangExam, YuketangExamDetail, YuketangSubjectUser } from '../../api/types'

/** 前三名奖牌（得分降序，无分排后不授奖） */
const MEDALS = ['🥇', '🥈', '🥉']
/** 学生表现表分页大小 */
const TABLE_PAGE_SIZE = 10

/** 宽松取数：stats_user（结构未实测）里的数字字段，兼容数字/数字串，缺失返 null */
function numOf(data: Record<string, unknown>, key: string): number | null {
  const v = data[key]
  if (typeof v === 'number' && Number.isFinite(v)) return v
  if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v))) return Number(v)
  return null
}

/** 有效分：score 为 >=0 的数字才计入统计（-1 未批改 / null 缺失不计入） */
function validScore(score: number | null | undefined): number | null {
  return typeof score === 'number' && score >= 0 ? score : null
}

/** 正确率展示值：0~1 视为比例 ×100，>1 视为已是百分数（雨课堂字段形态未实测的防御） */
function fmtRate(v: number): string {
  const pct = v > 0 && v <= 1 ? v * 100 : v
  return String(Math.round(pct * 10) / 10)
}

/** 半圆环仪表盘（内联 SVG 手绘，strokeDasharray 控制弧长，不引图表库） */
function StudentGauge({ done, total }: { done: number; total: number }) {
  const { token } = theme.useToken()
  const W = 260
  const H = 150
  const R = 112
  const CX = W / 2
  const CY = H - 10
  const ARC_LEN = Math.PI * R
  const ratio = total > 0 ? Math.min(Math.max(done / total, 0), 1) : 0
  const track = `M ${CX - R} ${CY} A ${R} ${R} 0 0 1 ${CX + R} ${CY}`
  return (
    <div style={{ position: 'relative', width: W, height: H, margin: '0 auto' }}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="学生完成情况仪表盘">
        <path d={track} fill="none" stroke={token.colorFillSecondary} strokeWidth={16} strokeLinecap="round" />
        {ratio > 0 ? (
          <path
            d={track}
            fill="none"
            stroke={token.colorPrimary}
            strokeWidth={16}
            strokeLinecap="round"
            strokeDasharray={`${ratio * ARC_LEN} ${ARC_LEN}`}
          />
        ) : null}
        {/* 刻度 0 ~ 总人数 */}
        <text x={CX - R} y={CY + 18} fontSize={11} fill={token.colorTextSecondary}>0</text>
        <text x={CX + R} y={CY + 18} fontSize={11} fill={token.colorTextSecondary} textAnchor="end">
          {total}
        </text>
      </svg>
      <div
        style={{
          position: 'absolute',
          inset: 0,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'flex-end',
          paddingBottom: 2,
        }}
      >
        <div style={{ color: token.colorText, lineHeight: 1.1 }}>
          <span style={{ fontSize: 34, fontWeight: 600 }}>{done}</span>
          <span style={{ fontSize: 16, marginLeft: 4 }}>人</span>
        </div>
        <div style={{ fontSize: 12, color: token.colorTextSecondary, marginTop: 2 }}>已完成考试</div>
      </div>
    </div>
  )
}

/** 分数分布柱状图（纯 div，10 分段 0-100，柱高按人数比例） */
function ScoreBars({ bins }: { bins: number[] }) {
  const { token } = theme.useToken()
  const max = Math.max(...bins, 0)
  return (
    <div style={{ display: 'flex', alignItems: 'stretch', gap: 8, marginTop: 12 }}>
      {bins.map((count, i) => (
        <div
          key={i}
          style={{
            flex: 1,
            minWidth: 0,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
          }}
        >
          <div style={{ fontSize: 11, color: token.colorTextSecondary, height: 16, lineHeight: '16px' }}>
            {count > 0 ? count : ''}
          </div>
          <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'center', height: 88, width: '100%' }}>
            <div
              style={{
                width: '72%',
                maxWidth: 30,
                height: max > 0 && count > 0 ? `${Math.max((count / max) * 100, 6)}%` : 0,
                background: token.colorPrimary,
                opacity: 0.85,
                borderRadius: '4px 4px 0 0',
              }}
            />
          </div>
          <div style={{ fontSize: 10, color: token.colorTextSecondary, marginTop: 4, whiteSpace: 'nowrap' }}>
            {i * 10}-{i === 9 ? 100 : (i + 1) * 10}
          </div>
        </div>
      ))}
    </div>
  )
}

/** 学生表现表行 = user_list 行 + 本地派生字段（排名 / 交卷态） */
interface StudentRow extends YuketangSubjectUser {
  key: number
  rank: number
  submitted: boolean
}

type StatusFilter = 'all' | 'submitted' | 'unsubmitted'

/** 考试列表页经 route state 携带的考试行（缺失或 id 不符则现查 exams 兜底） */
interface ExamRouteState {
  exam?: YuketangExam
}

/** sessionStorage 详情缓存记录形状（改结构需 bump key 版本号；fetchedAt 记录用） */
interface CachedDetail {
  detail: YuketangExamDetail
  fetchedAt: number
}

function detailCacheKey(classroomId: number, examId: number): string {
  return `ykt:detail:v1:${classroomId}:${examId}`
}

/** 读缓存：任何异常（隐私模式配额/JSON 损坏/形状不对）一律视为未命中，降级纯网络。 */
function readDetailCache(key: string): CachedDetail | null {
  try {
    const raw = window.sessionStorage.getItem(key)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === 'object') {
      const rec = parsed as Partial<CachedDetail>
      const d = rec.detail as Partial<YuketangExamDetail> | undefined
      // 宽松形状校验：关键字段在就用（stats 是宽松透传 Record，不细校）
      if (
        d &&
        typeof d === 'object' &&
        typeof d.exam_id === 'number' &&
        typeof d.classroom_id === 'number' &&
        Array.isArray(d.problems) &&
        Array.isArray(d.user_list)
      ) {
        return {
          detail: d as YuketangExamDetail,
          fetchedAt: typeof rec.fetchedAt === 'number' ? rec.fetchedAt : 0,
        }
      }
    }
  } catch {
    // sessionStorage 不可用或内容损坏：当缓存不存在处理
  }
  return null
}

/** 写缓存：隐私模式 setItem 抛错时静默忽略，页面功能不受影响。 */
function writeDetailCache(key: string, record: CachedDetail): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(record))
  } catch {
    // 缓存不可用就纯网络模式，不打断渲染
  }
}

export default function ExamDetailPage() {
  const { classroom_id: classroomIdParam, exam_id: examIdParam } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const app = AntdApp.useApp()
  const { message } = app
  const { token } = theme.useToken()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const classroomId = parseRouteId(classroomIdParam)
  const examId = parseRouteId(examIdParam)

  const stateExam = (location.state as ExamRouteState | null)?.exam ?? null
  const [exam, setExam] = useState<YuketangExam | null>(
    stateExam && stateExam.courseware_id === examId ? stateExam : null,
  )

  // 首帧就尝试用缓存做初始值：命中时仪表盘/学生表/题目提示全部立即渲染，零骨架
  const [initialDetail] = useState<YuketangExamDetail | null>(() => {
    if (classroomId === null || examId === null) return null
    return readDetailCache(detailCacheKey(classroomId, examId))?.detail ?? null
  })
  const [detail, setDetail] = useState<YuketangExamDetail | null>(initialDetail)
  // 仅无缓存冷启动时首屏才挂全屏骨架
  const [detailLoading, setDetailLoading] = useState(
    classroomId !== null && examId !== null && initialDetail === null,
  )
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailReconnect, setDetailReconnect] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  // 在途请求序号：换考试/卸载/新发请求时旧响应一律作废，防止乱序覆盖
  const detailSeqRef = useRef(0)

  /**
   * 拉取详情聚合。silent=true（缓存命中后的 SWR / 有内容时点「刷新」）：
   * 只转按钮 loading，失败保留当前内容 + 右上角轻提示；
   * silent=false（无缓存冷启动/全屏错误态重试）：全屏骨架 + 全屏错误兜底。
   * force=true 带 ?force=1 跳后端 60s 缓存（手动「刷新」按钮）。
   */
  const refreshDetail = useCallback(
    async (options: { force: boolean; silent: boolean }) => {
      if (classroomId === null || examId === null) return
      const seq = ++detailSeqRef.current
      if (options.silent) {
        setRefreshing(true)
      } else {
        setDetailLoading(true)
        setDetailError(null)
        setDetailReconnect(false)
        setDetail(null)
      }
      try {
        const data = await getYuketangExamDetail(examId, classroomId, options.force)
        if (seq !== detailSeqRef.current) return
        setDetail(data)
        writeDetailCache(detailCacheKey(classroomId, examId), {
          detail: data,
          fetchedAt: Date.now(),
        })
      } catch (err) {
        if (seq !== detailSeqRef.current) return
        if (options.silent) {
          // SWR/强刷失败：缓存/已显示内容继续挂着，只做轻提示，不弹全屏错误盖内容
          message.warning(`刷新失败：${errText(err, '考试详情加载失败')}，已保留当前内容`)
        } else {
          setDetail(null)
          setDetailError(errText(err, '考试详情加载失败'))
          setDetailReconnect(needsReconnectOrConnect(err))
        }
      } finally {
        if (seq === detailSeqRef.current) {
          setDetailLoading(false)
          setRefreshing(false)
        }
      }
    },
    [classroomId, examId, message],
  )

  // RoutedPage 按 pathname 整体重挂载：命中缓存时初始 state 已是缓存内容（零骨架），
  // 这里只负责后台 SWR（普通请求，不带 force）；未命中时初始 state 已挂骨架走冷启动。
  // refresh 在首个 await 前会同步置 loading——推到宏任务发起，避免 effect 内
  // 同步 setState 级联渲染（P-042/P-043 同口径）。
  useEffect(() => {
    if (classroomId === null || examId === null) return
    const silent = initialDetail !== null
    const timer = window.setTimeout(() => {
      void refreshDetail({ force: false, silent })
    }, 0)
    return () => {
      window.clearTimeout(timer)
      detailSeqRef.current += 1
    }
  }, [classroomId, examId, initialDetail, refreshDetail])

  // 考试行兜底（装饰性基本信息）：先吃考试清单的会话缓存瞬时显示标题，再网络兜底
  useEffect(() => {
    if (exam !== null || classroomId === null || examId === null) return
    const cached = readCachedYuketangExams(classroomId)
    const cachedHit = cached?.find((item) => item.courseware_id === examId) ?? null
    if (cachedHit) setExam(cachedHit)
    let alive = true
    getYuketangExams(classroomId)
      .then((exams) => {
        if (!alive) return
        setExam(exams.find((item) => item.courseware_id === examId) ?? null)
      })
      .catch(() => {
        /* 考试行拿不到就保持缓存/ null：时间区间不渲染 */
      })
    return () => {
      alive = false
    }
  }, [exam, classroomId, examId])

  const backToList = () => {
    navigate(classroomId !== null ? `/yuketang/classroom/${classroomId}` : '/yuketang')
  }

  /** 「一键导入」：确认后 POST import → 独立导入进度页（导入前全程只读，AC-V020-04） */
  const handleGrade = () => {
    if (classroomId === null || examId === null) return
    const title = exam?.title ?? `考试${examId}`
    app.modal.confirm({
      title: '发起长江雨课堂导入？',
      content: `将为「${title}」自动生成三材料并创建批次：逐生下载提交附件，耗时与人数相关；导入完成后进入契约配置页。`,
      okText: '开始导入',
      cancelText: '取消',
      onOk: async () => {
        const batchId = await startImportOrExplain(classroomId, examId, { ...app, navigate })
        if (batchId !== null) {
          navigate(`/yuketang/import/${batchId}`, {
            state: { classroomId, examId, examTitle: exam?.title ?? null },
          })
        }
      },
    })
  }

  /** 手动「刷新」：force=1 跳后端缓存强拉；已有内容走静默态（不清内容、按钮
   * 自身 loading），无内容（冷启动错误态）等同重试走全屏态 */
  const onManualRefresh = () => {
    void refreshDetail({ force: true, silent: detail !== null })
  }

  const handleViewPaper = () => {
    if (classroomId === null || examId === null || !detail || detail.problems.length === 0) return
    navigate(`/yuketang/classroom/${classroomId}/exam/${examId}/paper`, {
      state: { examTitle: exam?.title ?? `考试${examId}`, problems: detail.problems },
    })
  }

  // ---- 学生表现表（本地数据 + 本地过滤） ----
  const rows = useMemo<StudentRow[]>(() => {
    const list = detail?.user_list ?? []
    const sorted = [...list].sort(
      (a, b) => (validScore(b.score) ?? -1) - (validScore(a.score) ?? -1),
    )
    return sorted.map((u, i) => ({
      ...u,
      key: u.user_id,
      rank: i + 1,
      submitted: Boolean(u.submit_time),
    }))
  }, [detail])

  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [page, setPage] = useState(1)
  // 筛选变化在事件处理器里直接回第一页（防停留在超出页码范围的空页）
  const onSearchChange = (value: string) => {
    setSearch(value)
    setPage(1)
  }
  const onStatusFilterChange = (value: StatusFilter) => {
    setStatusFilter(value)
    setPage(1)
  }

  const submittedCount = useMemo(() => rows.filter((r) => r.submitted).length, [rows])
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows.filter((r) => {
      if (statusFilter === 'submitted' && !r.submitted) return false
      if (statusFilter === 'unsubmitted' && r.submitted) return false
      if (!q) return true
      return (
        (r.name ?? '').toLowerCase().includes(q) ||
        (r.number ?? '').toLowerCase().includes(q)
      )
    })
  }, [rows, search, statusFilter])

  // ---- 统计卡数据（stats_user 优先，缺省回退 user_list 自算） ----
  const gaugeDone = useMemo(() => {
    const stat = detail ? numOf(detail.stats_user, 'done_users_count') : null
    return stat ?? submittedCount
  }, [detail, submittedCount])
  const gaugeTotal = useMemo(() => {
    // P-040 真链路修正：全班分页形态下 total_count 是全班人数（含未提交）；
    // 摘要形态用 participation_users_count；都缺省回退全量行数
    const total = detail ? numOf(detail.stats_user, 'total_count') : null
    const participation = detail ? numOf(detail.stats_user, 'participation_users_count') : null
    return total ?? participation ?? rows.length
  }, [detail, rows.length])
  const doingCount = detail ? numOf(detail.stats_user, 'doing_users_count') : null
  // 未开始 = 未提交数（真实可算）；摘要形态有 not_start_users_count 时优先用
  const notStartCount = useMemo(() => {
    const stat = detail ? numOf(detail.stats_user, 'not_start_users_count') : null
    return stat ?? rows.length - submittedCount
  }, [detail, rows.length, submittedCount])

  const avgScore = useMemo(() => {
    const scores = rows
      .map((r) => validScore(r.score))
      .filter((s): s is number => s !== null)
    if (scores.length === 0) return null
    return Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 10) / 10
  }, [rows])

  const bins = useMemo(() => {
    const arr: number[] = Array.from({ length: 10 }, () => 0)
    rows.forEach((r) => {
      const s = validScore(r.score)
      if (s === null) return
      const idx = Math.min(Math.max(Math.floor(s / 10), 0), 9)
      arr[idx] += 1
    })
    return arr
  }, [rows])

  const objectiveCount = detail ? numOf(detail.stats_user, 'objective_problem_count') : null
  const correctRate = detail ? numOf(detail.stats_user, 'objective_user_correct_rate') : null

  // 题目列表降级文案（后端聚合层 problems_note）
  const problemsNote = detail?.problems_note ?? null

  const columns: ColumnsType<StudentRow> = [
    {
      title: '排名',
      dataIndex: 'rank',
      width: 76,
      render: (rank: number, row) =>
        rank <= MEDALS.length && validScore(row.score) !== null ? (
          <span style={{ fontSize: 16 }}>{MEDALS[rank - 1]}</span>
        ) : (
          rank
        ),
    },
    { title: '姓名', dataIndex: 'name', render: (v: string) => v || '—' },
    { title: '学号', dataIndex: 'number', render: (v: string | null) => v || '—' },
    {
      title: '学院',
      dataIndex: 'department_name',
      width: 150,
      render: (v: string | null) => v || '—',
    },
    {
      title: '行政班',
      dataIndex: 'tradition_class_name',
      width: 140,
      render: (v: string | null) => v || '—',
    },
    {
      title: '提交时间',
      dataIndex: 'submit_time',
      render: (v: string | null) => (v ? fmtDateTime(v) : '—'),
    },
    {
      title: '得分',
      dataIndex: 'score',
      render: (v: number | null, row) => {
        // 未提交（score=None）→ 「—」；已提交未批（score=-1）→ 「未批」
        if (!row.submitted) return <span style={{ color: token.colorTextTertiary }}>—</span>
        const s = validScore(v)
        return s !== null ? (
          <span style={{ fontWeight: 600 }}>{s}</span>
        ) : (
          <span style={{ color: token.colorTextTertiary }}>未批</span>
        )
      },
    },
    {
      title: '状态',
      dataIndex: 'submitted',
      render: (submitted: boolean) =>
        submitted ? (
          '已交卷'
        ) : (
          <span style={{ color: token.colorTextTertiary }}>未提交</span>
        ),
    },
  ]

  if (classroomId === null || examId === null) {
    return (
      <div style={{ padding: '24px 40px' }}>
        <Alert
          type="error"
          showIcon
          message="考试参数无效"
          description="请从考试列表重新进入。"
        />
      </div>
    )
  }

  /** 白卡通用样式（雨课堂 papersummary 卡片形态） */
  const cardStyle: CSSProperties = {
    background: token.colorBgContainer,
    borderRadius: 12,
    padding: 24,
  }
  const cardTitleStyle: CSSProperties = {
    fontSize: 16,
    fontWeight: 600,
    color: token.colorText,
    marginBottom: 16,
  }

  /** 主体内容三态（骨架 / 错误重试 / 详情） */
  const detailBody = detailLoading ? (
    <div style={{ ...cardStyle, marginBottom: 16 }}>
      <Skeleton active paragraph={{ rows: 8 }} />
    </div>
  ) : detailError ? (
    <Alert
      type="error"
      showIcon
      message={detailError}
      action={
        <Space>
          <Button
            size="small"
            onClick={() => void refreshDetail({ force: false, silent: false })}
          >
            重试
          </Button>
          {detailReconnect ? (
            <Button size="small" type="primary" loading={reconnecting} onClick={reconnectToHome}>
              重新扫码连接
            </Button>
          ) : null}
        </Space>
      }
    />
  ) : detail ? (
    <>
      {/* —— 两栏统计卡（左 学生统计 / 右 试卷统计） —— */}
      <Row gutter={16}>
        <Col xs={24} lg={12} style={{ marginBottom: 16 }}>
          <div style={{ ...cardStyle, height: '100%' }}>
            <div style={cardTitleStyle}>学生统计</div>
            <StudentGauge done={gaugeDone} total={gaugeTotal} />
            <div
              style={{
                marginTop: 12,
                textAlign: 'center',
                fontSize: 13,
                color: token.colorTextSecondary,
                display: 'flex',
                justifyContent: 'center',
                alignItems: 'center',
                gap: 6,
                flexWrap: 'wrap',
              }}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: '50%',
                    background: token.colorTextQuaternary,
                    display: 'inline-block',
                  }}
                />
                未开始 {notStartCount} 人
              </span>
              {doingCount !== null ? (
                <>
                  <span>·</span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <span
                      style={{
                        width: 8,
                        height: 8,
                        borderRadius: '50%',
                        background: token.colorPrimary,
                        display: 'inline-block',
                      }}
                    />
                    进行中 {doingCount} 人
                  </span>
                </>
              ) : null}
            </div>
            <div style={{ marginTop: 20, textAlign: 'center' }}>
              <Tooltip title={detail.problems.length === 0 ? '该考试没有主观题，暂无可查看的试卷内容' : ''}>
                <span>
                  <Button
                    type="primary"
                    disabled={detail.problems.length === 0}
                    onClick={handleViewPaper}
                  >
                    查看试卷
                  </Button>
                </span>
              </Tooltip>
            </div>
          </div>
        </Col>
        <Col xs={24} lg={12} style={{ marginBottom: 16 }}>
          <div style={{ ...cardStyle, height: '100%' }}>
            <div style={cardTitleStyle}>试卷统计</div>
            <div style={{ textAlign: 'center', marginTop: 4 }}>
              <div style={{ color: token.colorText, lineHeight: 1.2 }}>
                <span style={{ fontSize: 34, fontWeight: 600 }}>{avgScore ?? '-'}</span>
              </div>
              <div style={{ fontSize: 12, color: token.colorTextSecondary, marginTop: 2 }}>
                平均分
              </div>
            </div>
            {avgScore === null ? (
              <div
                style={{
                  textAlign: 'center',
                  fontSize: 12,
                  color: token.colorTextTertiary,
                  marginTop: 8,
                }}
              >
                雨课堂尚未公布得分
              </div>
            ) : null}
            <ScoreBars bins={bins} />
            {objectiveCount !== null && objectiveCount > 0 ? (
              <div style={{ marginTop: 20 }}>
                <div style={{ fontSize: 14, color: token.colorText }}>
                  客观题数{' '}
                  <span style={{ fontWeight: 600 }}>{objectiveCount}</span> · 正确率{' '}
                  <span style={{ fontWeight: 600 }}>
                    {correctRate !== null ? `${fmtRate(correctRate)}%` : '-'}
                  </span>
                </div>
                {correctRate !== null ? (
                  <Progress
                    percent={Math.min(Math.max(correctRate > 0 && correctRate <= 1 ? correctRate * 100 : correctRate, 0), 100)}
                    showInfo={false}
                    strokeWidth={8}
                    style={{ marginTop: 8 }}
                  />
                ) : null}
              </div>
            ) : null}
            {detail.problems.length > 0 ? (
              <div style={{ marginTop: 20, fontSize: 14, color: token.colorText }}>
                主观题数 <span style={{ fontWeight: 600 }}>{detail.problems.length}</span> · 满分{' '}
                <span style={{ fontWeight: 600 }}>{exam?.total_score ?? '-'}</span>
              </div>
            ) : null}
          </div>
        </Col>
      </Row>

      {/* —— 学生表现表（白卡：搜索 + radio 筛选 + 本地表格） —— */}
      <div style={{ ...cardStyle, marginBottom: 16 }}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            flexWrap: 'wrap',
            marginBottom: 12,
          }}
        >
          <div style={{ fontSize: 16, fontWeight: 600, color: token.colorText }}>学生表现</div>
          <Space wrap>
            <Radio.Group
              value={statusFilter}
              onChange={(e) => onStatusFilterChange(e.target.value as StatusFilter)}
            >
              <Radio value="all">
                全部{' '}
                <Badge count={rows.length} color={token.colorPrimary} size="small" showZero />
              </Radio>
              <Radio value="submitted">
                已提交{' '}
                <Badge count={submittedCount} color={token.colorPrimary} size="small" showZero />
              </Radio>
              <Radio value="unsubmitted">
                未提交{' '}
                <Badge
                  count={rows.length - submittedCount}
                  color={token.colorPrimary}
                  size="small"
                  showZero
                />
              </Radio>
            </Radio.Group>
            <Input
              allowClear
              prefix={<SearchOutlined style={{ color: token.colorTextQuaternary }} />}
              placeholder="搜索姓名 / 学号"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              style={{ width: 220 }}
            />
          </Space>
        </div>
        <Table<StudentRow>
          size="middle"
          columns={columns}
          dataSource={filtered}
          rowKey="key"
          scroll={{ x: 1000 }}
          pagination={{
            current: page,
            pageSize: TABLE_PAGE_SIZE,
            onChange: setPage,
            showSizeChanger: false,
            showTotal: (t) => `共 ${t} 人`,
          }}
          locale={{
            emptyText: rows.length === 0 ? detail.user_list_note || '暂无学生名单' : '无匹配学生',
          }}
        />
      </div>

      <Typography.Paragraph type="secondary" style={{ marginTop: 0 }}>
        详情为只读展示；点「一键导入」之前系统对长江雨课堂零数据改动（全程只读）。
      </Typography.Paragraph>
    </>
  ) : null

  return (
    <div style={{ padding: '24px 40px' }}>
      {/* —— 返回考试列表 —— */}
      <div style={{ marginBottom: 12 }}>
        <a
          onClick={backToList}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            fontSize: 13,
            color: token.colorTextSecondary,
            cursor: 'pointer',
          }}
        >
          <ArrowLeftOutlined style={{ marginRight: 6 }} />
          返回考试列表
        </a>
      </div>

      {/* —— 头部行：考试标题 + 时间区间灰字 + 右侧「一键导入」主蓝实心按钮 —— */}
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 16,
          flexWrap: 'wrap',
          marginBottom: 16,
        }}
      >
        <div style={{ minWidth: 0 }}>
          <div
            style={{
              fontSize: 20,
              fontWeight: 600,
              color: token.colorText,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {exam?.title ?? `考试${examId}`}
          </div>
          {exam ? (
            <div style={{ marginTop: 6, fontSize: 13, color: token.colorTextSecondary }}>
              {fmtDateTime(exam.create_time)} ~{' '}
              {exam.deadline ? fmtDateTime(exam.deadline) : '未设置'}
            </div>
          ) : null}
        </div>
        <Space>
          <Button
            icon={<ReloadOutlined />}
            loading={refreshing}
            disabled={detailLoading}
            onClick={onManualRefresh}
          >
            刷新
          </Button>
          <Button
            type="primary"
            disabled={detail !== null && detail.problems.length === 0}
            onClick={handleGrade}
          >
            一键导入
          </Button>
        </Space>
      </div>

      {/* —— 无主观题警示（透出后端 problems_note，解释按钮禁用原因） —— */}
      {detail !== null && detail.problems.length === 0 ? (
        <Alert
          type="warning"
          showIcon
          message="该考试没有主观题，无法导入批改"
          description={problemsNote || undefined}
          style={{ marginBottom: 16 }}
        />
      ) : null}

      {detailBody}
    </div>
  )
}
