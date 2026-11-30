/**
 * 雨课堂·考试列表页（v0.2.0 分页重构 + P-039 一比一仿雨课堂班级教学日志页）：
 * - 顶部班级头部横幅（白→淡蓝渐变，高约 110px：课程名 22px 粗 + 班级名胶囊标签 +
 *   人数/学期元信息小字）；横幅上方给「返回班级列表」链接（回 /yuketang，承担原
 *   PageContainer onBack 职责）；
 * - 下方考试条目卡列表（白底圆角卡）替代原表格：左「考试」描边胶囊标签（浅蓝底
 *   蓝字，单源 entryPieces）+ 考试标题粗体 + 元信息灰字（满分/共N题/截止时间），
 *   右侧「未完成人数」「完成人数」大数字 + 小灰字标签，最右「批改」主蓝按钮；
 *   点条目或批改 → navigate 进考试详情独立页（exam 行经 state 携带，逻辑不变）；
 * - 班级信息优先取首页 route state（YuketangClassroom）；课程名 route state 未携带，
 *   挂载后现查 GET classes 兜底一次（仅一次，失败静默落班级名兜底）；
 * - 会话失效/尚未连接给「重新扫码连接」：清凭证 → 重新发起扫码 → 回连接页展示
 *   二维码（AC-V020-02 自救路径，连接 UI 单源在 /yuketang）；
 * - P-040/P-043 可批改判定：走全班批量端点一次返回，按钮状态整体渲染（不再逐场
 *   串行蹦出）；判定完成前批改按钮灰色禁用，gradable=false → 灰色禁用「暂不支持」。
 *   首帧先读 sessionStorage 缓存（ykt:gradable:v1:{classroomId}），命中即终态、
 *   零等待；无论是否命中，挂载后都发一次批量请求做 SWR 后台静默刷新，结果整体
 *   setState 并写回缓存；批量请求失败为装饰性数据失败——有缓存保留缓存，无缓存
 *   保持禁用态，不弹全屏错误；「刷新」按钮重拉列表并 force=1 强制重判。
 *   损坏 JSON/隐私模式 try/catch 降级纯网络。map key 与 openExam 同口径：
 *   courseware_id ?? id（与后端返回 exam_id 口径一致）。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Empty, Skeleton, Space, theme } from 'antd'
import {
  ArrowLeftOutlined,
  CalendarOutlined,
  ReloadOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangClasses, getYuketangExams, getYuketangExamsGradable } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'
import { YKT_CLASS_BANNER_GRADIENT } from '../../theme'
import { ExamKindPill, StatNumber } from './entryPieces'
import { fmtDateTime, needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'
import type { YuketangClassroom, YuketangExam, YuketangGradableItem } from '../../api/types'

/** 首页点班级时经 route state 携带的班级信息（缺失或 id 不符则现查兜底） */
interface ClassroomRouteState {
  classroom?: YuketangClassroom
}

/** sessionStorage 可批改缓存记录形状（改结构需 bump key 版本号；fetchedAt 记录用） */
interface CachedGradable {
  fetchedAt: number
  results: YuketangGradableItem[]
}

function gradableCacheKey(classroomId: number): string {
  return `ykt:gradable:v1:${classroomId}`
}

/** 读缓存：任何异常（隐私模式配额/JSON 损坏/形状不对）一律视为未命中，降级纯网络。 */
function readGradableCache(classroomId: number): CachedGradable | null {
  try {
    const raw = window.sessionStorage.getItem(gradableCacheKey(classroomId))
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === 'object') {
      const rec = parsed as Partial<CachedGradable>
      if (Array.isArray(rec.results)) {
        const results = rec.results.filter(
          (item): item is YuketangGradableItem =>
            !!item &&
            typeof item === 'object' &&
            typeof (item as YuketangGradableItem).exam_id === 'number' &&
            typeof (item as YuketangGradableItem).gradable === 'boolean',
        )
        return {
          fetchedAt: typeof rec.fetchedAt === 'number' ? rec.fetchedAt : 0,
          results,
        }
      }
    }
  } catch {
    // sessionStorage 不可用或内容损坏：当缓存不存在处理
  }
  return null
}

/** 写缓存：隐私模式 setItem 抛错时静默忽略，页面功能不受影响。 */
function writeGradableCache(classroomId: number, record: CachedGradable): void {
  try {
    window.sessionStorage.setItem(gradableCacheKey(classroomId), JSON.stringify(record))
  } catch {
    // 缓存不可用就纯网络模式，不打断渲染
  }
}

/** 批量结果 → exam_id → gradable 查找表（一次构造，渲染期零计算）。 */
function toGradableMap(results: YuketangGradableItem[]): Record<number, boolean> {
  const map: Record<number, boolean> = {}
  for (const item of results) {
    map[item.exam_id] = item.gradable
  }
  return map
}

/** 班级头部横幅信息：课程名 + 班级名 + 人数/学期（courseName 仅现查可得） */
interface ClassBannerInfo {
  className: string
  courseName: string | null
  studentsCount: number | null
  term: number | null
}

export default function ExamListPage() {
  const { classroom_id: classroomIdParam } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const { token } = theme.useToken()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const classroomId = parseRouteId(classroomIdParam)

  const stateClassroom = (location.state as ClassroomRouteState | null)?.classroom ?? null
  const [classInfo, setClassInfo] = useState<ClassBannerInfo | null>(
    stateClassroom && stateClassroom.id === classroomId
      ? {
          className: stateClassroom.name,
          courseName: null,
          studentsCount: stateClassroom.students_count,
          term: stateClassroom.term,
        }
      : null,
  )

  const [exams, setExams] = useState<YuketangExam[] | null>(null)
  const [examsLoading, setExamsLoading] = useState(false)
  const [examsError, setExamsError] = useState<string | null>(null)
  const [examsReconnect, setExamsReconnect] = useState(false)
  // P-043 可批改判定：key = courseware_id ?? id（与 openExam/后端 exam_id 同口径）。
  // 首帧先吃 sessionStorage：命中缓存时所有按钮立即终态，不出现逐场蹦；未命中为 {}，
  // 按钮保持禁用直到批量 SWR 响应整体写入。
  const [gradableMap, setGradableMap] = useState<Record<number, boolean>>(() => {
    if (classroomId === null) return {}
    const cached = readGradableCache(classroomId)
    return cached ? toGradableMap(cached.results) : {}
  })

  // 在途批量请求序号：换班级/卸载/新请求时旧响应一律作废，防止乱序覆盖
  const gradableSeqRef = useRef(0)

  /**
   * 拉全班可批改判定（批量端点，整体一次 setState）。force=true 带 ?force=1
   * 跳后端 TTL 缓存（「刷新」按钮用）。装饰性数据：失败保留现有 map/缓存，
   * 无缓存时按钮保持禁用态，不弹全屏错。
   */
  const refreshGradable = useCallback(
    async (force: boolean) => {
      if (classroomId === null) return
      const seq = ++gradableSeqRef.current
      try {
        const results = await getYuketangExamsGradable(classroomId, force)
        if (seq !== gradableSeqRef.current) return
        setGradableMap(toGradableMap(results))
        writeGradableCache(classroomId, { fetchedAt: Date.now(), results })
      } catch {
        // 静默：有缓存/已显示的判定保留，无缓存保持禁用态
      }
    },
    [classroomId],
  )

  const loadExams = useCallback(
    (forceGradable = false) => {
      if (classroomId === null) return
      setExamsLoading(true)
      setExamsError(null)
      setExamsReconnect(false)
      // 「刷新」：重拉列表的同时 force=1 强制重判（与列表并行，互不依赖）；
      // 重判结果回来前现有按钮状态保留，不清空（避免终态闪回禁用）。
      if (forceGradable) {
        void refreshGradable(true)
      }
      getYuketangExams(classroomId)
        .then((data) => setExams(data))
        .catch((err) => {
          setExams(null)
          setExamsError(errText(err, '考试列表加载失败'))
          setExamsReconnect(needsReconnectOrConnect(err))
        })
        .finally(() => setExamsLoading(false))
    },
    [classroomId, refreshGradable],
  )

  useEffect(() => {
    loadExams(false)
  }, [loadExams])

  // P-043 SWR：挂载即发一次批量判定（不依赖考试列表——后端自行 teach_log 取全班）。
  // 命中缓存时首帧已终态，这里只做后台静默刷新；推宏任务发起避免 effect 内同步
  // setState 级联（ExamPaperPage P-042 同口径）。
  useEffect(() => {
    if (classroomId === null) return
    const timer = window.setTimeout(() => {
      void refreshGradable(false)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      gradableSeqRef.current += 1
    }
  }, [classroomId, refreshGradable])

  // 班级横幅信息兜底现查（courseName 仅现查可得；route state 命中时也现查补课程名）。
  // 注意不能用「只跑一次」ref：StrictMode 双执行下第一次的结果会被 cleanup
  // 的 alive=false 丢弃、第二次又被 ref 挡住，兜底永远不落（真机实测踩中）。
  useEffect(() => {
    if (classroomId === null) return
    let alive = true
    getYuketangClasses()
      .then((courses) => {
        if (!alive) return
        const course =
          courses.find((c) => c.classrooms.some((r) => r.id === classroomId)) ?? null
        const room = course?.classrooms.find((r) => r.id === classroomId) ?? null
        setClassInfo((prev) => ({
          className: room?.name ?? prev?.className ?? `班级 ${classroomId}`,
          courseName: course?.name ?? prev?.courseName ?? null,
          studentsCount: room?.students_count ?? prev?.studentsCount ?? null,
          term: room?.term ?? prev?.term ?? null,
        }))
      })
      .catch(() => {
        if (alive) {
          setClassInfo((prev) => prev ?? {
            className: `班级 ${classroomId}`,
            courseName: null,
            studentsCount: null,
            term: null,
          })
        }
      })
    return () => {
      alive = false
    }
  }, [classroomId])

  /** 点条目或「批改」→ 考试详情独立页（exam 行经 state 携带，省一次列表现查） */
  const openExam = (exam: YuketangExam) => {
    if (classroomId === null) return
    navigate(`/yuketang/classroom/${classroomId}/exam/${exam.courseware_id ?? exam.id}`, {
      state: { exam },
    })
  }

  if (classroomId === null) {
    return (
      <div style={{ padding: '24px 40px' }}>
        <Alert
          type="error"
          showIcon
          message="班级参数无效"
          description="请从长江雨课堂页重新选择班级进入。"
        />
      </div>
    )
  }

  const bannerTitle = classInfo?.courseName ?? classInfo?.className ?? `班级 ${classroomId}`

  return (
    <div style={{ padding: '24px 40px' }}>
      {/* —— 返回班级列表（原 PageContainer onBack 职责） —— */}
      <div style={{ marginBottom: 12 }}>
        <a
          onClick={() => navigate('/yuketang')}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            fontSize: 13,
            color: token.colorTextSecondary,
            cursor: 'pointer',
          }}
        >
          <ArrowLeftOutlined style={{ marginRight: 6 }} />
          返回班级列表
        </a>
      </div>

      {/* —— 班级头部横幅（白→淡蓝渐变，课程名粗体 + 班级名胶囊 + 元信息） —— */}
      <div
        style={{
          background: YKT_CLASS_BANNER_GRADIENT,
          borderRadius: 12,
          padding: '20px 24px',
          minHeight: 110,
          marginBottom: 16,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 22, fontWeight: 600, color: token.colorText }}>
            {bannerTitle}
          </span>
          {classInfo?.courseName ? (
            <span
              style={{
                background: token.colorBgContainer,
                border: `1px solid ${token.colorBorderSecondary}`,
                borderRadius: 6,
                padding: '2px 10px',
                fontSize: 13,
                color: token.colorText,
              }}
            >
              {classInfo.className}
            </span>
          ) : null}
        </div>
        <div
          style={{
            marginTop: 12,
            display: 'flex',
            alignItems: 'center',
            gap: 16,
            fontSize: 13,
            color: token.colorTextSecondary,
          }}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <UserOutlined />
            {classInfo?.studentsCount ?? '-'}
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <CalendarOutlined />
            学期 {classInfo?.term ?? '-'}
          </span>
        </div>
      </div>

      {/* —— 考试条目卡列表（班级教学日志形态） —— */}
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
        <Button icon={<ReloadOutlined />} onClick={() => loadExams(true)}>
          刷新
        </Button>
      </div>
      {examsLoading ? (
        <Skeleton active paragraph={{ rows: 4 }} />
      ) : examsError ? (
        <Alert
          type="error"
          showIcon
          message={examsError}
          action={
            <Space>
              <Button size="small" onClick={() => loadExams(false)}>
                重试
              </Button>
              {examsReconnect ? (
                <Button
                  size="small"
                  type="primary"
                  loading={reconnecting}
                  onClick={reconnectToHome}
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
        exams.map((exam) => {
          // 判定 key 与 openExam、后端返回 exam_id 同口径：courseware_id 优先，缺失回退活动 id
          const gradableKey = exam.courseware_id ?? exam.id
          return (
          <div
            key={exam.id}
            onClick={() => openExam(exam)}
            style={{
              background: token.colorBgContainer,
              borderRadius: 8,
              padding: '16px 24px',
              marginBottom: 12,
              display: 'flex',
              alignItems: 'center',
              gap: 24,
              flexWrap: 'wrap',
              cursor: 'pointer',
              transition: 'box-shadow 0.2s',
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.boxShadow = token.boxShadowTertiary
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.boxShadow = 'none'
            }}
          >
            <span style={{ alignSelf: 'flex-start', marginTop: 2 }}>
              <ExamKindPill text="考试" />
            </span>
            <div style={{ flex: '1 1 260px', minWidth: 0 }}>
              <div
                style={{
                  fontSize: 16,
                  fontWeight: 600,
                  color: token.colorText,
                  marginBottom: 8,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {exam.title ?? `考试${exam.id}`}
              </div>
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  gap: 12,
                  fontSize: 13,
                  color: token.colorTextSecondary,
                }}
              >
                <span>满分： {exam.total_score !== null ? `${exam.total_score}分` : '-'}</span>
                <span>共 {exam.problem_count ?? '-'} 题</span>
                <span>截止时间： {exam.deadline ? fmtDateTime(exam.deadline) : '未设置'}</span>
              </div>
            </div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 32,
                paddingLeft: 24,
                borderLeft: `1px solid ${token.colorBorderSecondary}`,
              }}
            >
              <StatNumber value={exam.unfinished} label="未完成人数" />
              <StatNumber value={exam.finished} label="完成人数" />
            </div>
            <Button
              type="primary"
              disabled={gradableMap[gradableKey] !== true}
              onClick={(e) => {
                e.stopPropagation()
                openExam(exam)
              }}
            >
              {gradableMap[gradableKey] === false ? '暂不支持' : '批改'}
            </Button>
          </div>
          )
        })
      )}
    </div>
  )
}
