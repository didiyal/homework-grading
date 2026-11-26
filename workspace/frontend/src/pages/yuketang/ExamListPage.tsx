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
 * - P-040 可批改判定：列表加载完成后逐场调 gradable 轻端点，判定完成前批改
 *   按钮灰色禁用；gradable=false → 灰色禁用「暂不支持」（失败静默保持禁用）。
 */
import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Empty, Skeleton, Space, theme } from 'antd'
import {
  ArrowLeftOutlined,
  CalendarOutlined,
  ReloadOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangClasses, getYuketangExamGradable, getYuketangExams } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'
import { YKT_CLASS_BANNER_GRADIENT } from '../../theme'
import { ExamKindPill, StatNumber } from './entryPieces'
import { fmtDateTime, needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'
import type { YuketangClassroom, YuketangExam } from '../../api/types'

/** 首页点班级时经 route state 携带的班级信息（缺失或 id 不符则现查兜底） */
interface ClassroomRouteState {
  classroom?: YuketangClassroom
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
  // P-040 可批改判定：exam.id → gradable（缺项 = 判定中，按钮先禁用）
  const [gradableMap, setGradableMap] = useState<Record<number, boolean>>({})

  const loadExams = useCallback(() => {
    if (classroomId === null) return
    setExamsLoading(true)
    setExamsError(null)
    setExamsReconnect(false)
    setGradableMap({}) // 刷新后旧判定作废，重走轻端点
    getYuketangExams(classroomId)
      .then((data) => setExams(data))
      .catch((err) => {
        setExams(null)
        setExamsError(errText(err, '考试列表加载失败'))
        setExamsReconnect(needsReconnectOrConnect(err))
      })
      .finally(() => setExamsLoading(false))
  }, [classroomId])

  useEffect(() => {
    loadExams()
  }, [loadExams])

  // P-040：列表加载完成后逐场判定「可批改」（串行——后端 client 自带 0.3s 间隔，
  // 前端不并发轰接口）。判定是装饰性增强：单场失败静默，保持禁用态即可。
  useEffect(() => {
    if (exams === null || exams.length === 0 || classroomId === null) return
    let alive = true
    const run = async () => {
      for (const exam of exams) {
        const examId = exam.courseware_id ?? exam.id
        try {
          const res = await getYuketangExamGradable(examId, classroomId)
          if (!alive) return
          setGradableMap((prev) => ({ ...prev, [exam.id]: res.gradable }))
        } catch {
          // 失败静默：该场考试留在禁用态
        }
      }
    }
    void run()
    return () => {
      alive = false
    }
  }, [exams, classroomId])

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
        <Button icon={<ReloadOutlined />} onClick={loadExams}>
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
              <Button size="small" onClick={loadExams}>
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
        exams.map((exam) => (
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
              disabled={gradableMap[exam.id] !== true}
              onClick={(e) => {
                e.stopPropagation()
                openExam(exam)
              }}
            >
              {gradableMap[exam.id] === false ? '暂不支持' : '批改'}
            </Button>
          </div>
        ))
      )}
    </div>
  )
}
