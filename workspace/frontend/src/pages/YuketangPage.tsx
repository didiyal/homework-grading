/**
 * 长江雨课堂链路首页（v0.2.0 分页重构 + P-039 全站 UI 大改改版）：
 * 2026-11-25 用户批注「选择班级是进入新的页面，类似雨课堂一样」→ 单页三段拆为
 * 独立路由分页：本页 = 连接 + 班级选择页；考试列表 / 考试详情 / 导入进度三页见
 * pages/yuketang/（路由注册见 main.tsx）。
 * P-039 改版（对照 yuketang-style-spec.md §3）：
 * 1. PageHeader「长江雨课堂导入」标题删除（顶栏统一标题）；已连接态页内不再有
 *    「已连接（连接时间…）断开连接」状态横条——连接状态改在顶栏展示，断开入口在
 *    顶栏连接态/头像下拉（App.tsx），本页不再持有断开按钮。
 * 2. 未连接/connecting/failed 态：页内居中白卡保留原扫码连接流程（逻辑不变）。
 * 3. 班级段一比一仿雨课堂工作台：按课程分组（课程名 16px 粗体组标题），组内班级
 *    渐变横幅卡（紫/橙/蓝/青按序循环，theme.ts 单源；白字班级名 20px 粗体 + 底部行
 *    「人数 N · 学期」，圆角 12px、高 142px，每行 3 张响应式降列），点整卡 →
 *    navigate /yuketang/classroom/{id} 进考试列表页（classroom 行经 route state 携带）。
 * 4. 连接成功/断开广播 yuketangEvents 会话事件（顶栏连接态同步）；并监听外部会话
 *    事件重拉快照——顶栏断开时本页立即回落到连接卡，不残留班级列表。
 * 轮询照 ProgressPage 模板走 usePolling（shouldContinue=connecting、onError 停表，
 * 卸载清理在 hook 内）。错误统一 errText；会话失效（yuketang_session_expired）给
 * 「重新扫码连接」自救路径（AC-V020-02：失效提示重新连接而非报错栈）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert,
  App as AntdApp,
  Button,
  Card,
  Col,
  Empty,
  Image,
  Row,
  Skeleton,
  Space,
  Spin,
  Typography,
  theme,
} from 'antd'
import { CalendarOutlined, QrcodeOutlined, ReloadOutlined, UserOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import {
  connectYuketang,
  disconnectYuketang,
  getYuketangClasses,
  getYuketangSession,
} from '../api/yuketang'
import { usePolling, DEFAULT_POLL_INTERVAL_MS } from '../hooks/usePolling'
import { ErrorCode } from '../shared/constants'
import { errText, isApiErrorCode } from '../shared/errorMessage'
import { YUKETANG_SESSION_CHANGED, notifyYuketangSessionChanged } from '../shared/yuketangEvents'
import {
  YKT_CARD_GRADIENTS,
  YKT_CARD_HEIGHT,
  YKT_CARD_TEXT,
  YKT_CARD_TEXT_SOFT,
} from '../theme'
import { needsReconnect } from './yuketang/utils'
import type { YuketangClassroom, YuketangCourse, YuketangSession } from '../api/types'

/** 班级卡渐变按序循环（紫/橙/蓝/青，跨课程连续计数；色值单源 theme.ts） */
function assignGradients(courses: YuketangCourse[]): Map<number, string> {
  const gradients = new Map<number, string>()
  let index = 0
  for (const course of courses) {
    for (const room of course.classrooms) {
      gradients.set(room.id, YKT_CARD_GRADIENTS[index % YKT_CARD_GRADIENTS.length])
      index += 1
    }
  }
  return gradients
}

/**
 * 班级渐变横幅卡（雨课堂课程卡形态一比一）：白字班级名 20px 粗体 + 底部行
 * 「人数 N · 学期」；圆角 12px、高 142px、无边框无阴影，整卡可点。
 */
function ClassroomCard({
  room,
  gradient,
  onSelect,
}: {
  room: YuketangClassroom
  gradient: string
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      style={{
        width: '100%',
        height: YKT_CARD_HEIGHT,
        borderRadius: 12,
        border: 'none',
        background: gradient,
        color: YKT_CARD_TEXT,
        padding: '20px 24px',
        cursor: 'pointer',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'stretch',
        justifyContent: 'space-between',
        textAlign: 'left',
        transition: 'filter 0.2s',
        overflow: 'hidden',
      }}
      onMouseEnter={(e) => {
        e.currentTarget.style.filter = 'brightness(1.06)'
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.filter = ''
      }}
    >
      <span
        style={{
          fontSize: 20,
          fontWeight: 600,
          lineHeight: 1.4,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
      >
        {room.name}
      </span>
      <span
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          fontSize: 13,
          color: YKT_CARD_TEXT_SOFT,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
        }}
      >
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <UserOutlined />
          {room.students_count ?? 0}
        </span>
        <span>·</span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <CalendarOutlined />
          学期 {room.term ?? '-'}
        </span>
      </span>
    </button>
  )
}

export default function YuketangPage() {
  const navigate = useNavigate()
  const { message } = AntdApp.useApp()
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

  /**
   * 连接状态轮询（照 ProgressPage 模板）：进页先拉一次快照（覆盖服务重启后
   * 仍连接 / 上次 connecting 进行中两种接管场景）；仅 connecting 挂表。
   * 终态（connected/failed）广播会话事件，顶栏连接态随之同步。
   */
  const { start: startSessionPolling } = usePolling(getYuketangSession, {
    autoStartOnMount: true,
    shouldContinue: (s) => s.state === 'connecting',
    onData: (s) => {
      setSessionError(null)
      setSession(s)
      if (s.state !== 'connecting') notifyYuketangSessionChanged()
    },
    onError: (err) => setSessionError(errText(err, '连接状态获取失败')),
  })

  /** 外部会话变化（顶栏断开等）：重拉快照，本页立即回落到连接卡，不残留班级列表 */
  useEffect(() => {
    const handler = () => {
      getYuketangSession()
        .then((s) => setSession(s))
        .catch(() => {
          /* 拉取失败保留当前态 */
        })
    }
    window.addEventListener(YUKETANG_SESSION_CHANGED, handler)
    return () => window.removeEventListener(YUKETANG_SESSION_CHANGED, handler)
  }, [])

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

  // 已连接才拉班级树；离开 connected 态清空班级数据（断开即失效）
  useEffect(() => {
    if (session?.state === 'connected') {
      loadCourses()
    } else {
      setCourses(null)
      setCoursesError(null)
      setCoursesReconnect(false)
    }
  }, [session?.state, loadCourses])

  /** 点班级 → 考试列表独立页（classroom 行经 state 携带，列表页兜底现查班级名） */
  const handleSelectClassroom = (room: YuketangClassroom) => {
    navigate(`/yuketang/classroom/${room.id}`, { state: { classroom: room } })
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

  const gradients = courses !== null ? assignGradients(courses) : null

  return (
    <div style={{ padding: '24px 40px' }}>
      {/* —— 已连接：班级段为页面主体（雨课堂工作台形态） —— */}
      {session?.state === 'connected' ? (
        <>
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
            <Button icon={<ReloadOutlined />} onClick={loadCourses}>
              刷新
            </Button>
          </div>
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
            courses.map((course) => (
              <section key={course.id} style={{ marginBottom: 8 }}>
                <div
                  style={{
                    fontSize: 16,
                    fontWeight: 600,
                    color: token.colorText,
                    margin: '8px 0 16px',
                  }}
                >
                  {course.name}
                </div>
                {course.classrooms.length === 0 ? (
                  <Typography.Text type="secondary">该课程暂无班级</Typography.Text>
                ) : (
                  <Row gutter={[16, 16]}>
                    {course.classrooms.map((room) => (
                      <Col key={room.id} xs={24} md={12} lg={8}>
                        <ClassroomCard
                          room={room}
                          gradient={gradients?.get(room.id) ?? YKT_CARD_GRADIENTS[0]}
                          onSelect={() => handleSelectClassroom(room)}
                        />
                      </Col>
                    ))}
                  </Row>
                )}
              </section>
            ))
          )}
        </>
      ) : (
        /* —— 未连接/connecting/failed：页内居中白卡保留原扫码连接流程 —— */
        <Card style={{ maxWidth: 520, margin: '48px auto' }} styles={{ body: { padding: 24 } }}>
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
        </Card>
      )}
    </div>
  )
}
