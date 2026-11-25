/**
 * 长江雨课堂链路首页（v0.2.0 delta FR-V020-02~06，architecture §3）：
 * 2026-11-25 用户批注「选择班级是进入新的页面，类似雨课堂一样」→ 单页三段拆为
 * 独立路由分页：本页 = 连接 + 班级选择页；考试列表 / 考试详情 / 导入进度三页见
 * pages/yuketang/（路由注册见 main.tsx）。
 * 1. 连接段：GET /session 快照分态——未连接（连接按钮）/ connecting（二维码轮询）/
 *    failed（原因 + 重试）；已连接折叠为状态条（已连接 + 断开按钮），班级选择为主体。
 * 2. 班级段（已连接时的页面主体）：GET /classes 课程卡片 → 班级行两级（班级名/学期/
 *    人数；视觉模仿长江雨课堂教师端 familiar 形态）；点班级 → navigate
 *    /yuketang/classroom/{id} 进考试列表页（classroom 行经 route state 携带）。
 * 轮询照 ProgressPage 模板走 usePolling（shouldContinue=connecting、onError 停表，
 * 卸载清理在 hook 内）。错误统一 errText；会话失效（yuketang_session_expired）给
 * 「重新扫码连接」自救路径（AC-V020-02：失效提示重新连接而非报错栈）。
 */
import { useCallback, useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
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
  Tag,
  Typography,
  theme,
} from 'antd'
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
  getYuketangSession,
} from '../api/yuketang'
import { usePolling, DEFAULT_POLL_INTERVAL_MS } from '../hooks/usePolling'
import { ErrorCode } from '../shared/constants'
import { errText, isApiErrorCode } from '../shared/errorMessage'
import { needsReconnect } from './yuketang/utils'
import type { YuketangClassroom, YuketangCourse, YuketangSession } from '../api/types'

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

  /** 断开连接（DELETE，二次确认；依赖长江雨课堂的班级段随之清空） */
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

  // 已连接态：连接段折叠为状态条（本页主体让位班级选择）
  const connectedBarStyle: CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    flexWrap: 'wrap',
    padding: '10px 16px',
    border: `1px solid ${token.colorBorderSecondary}`,
    borderRadius: token.borderRadiusLG,
    background: token.colorBgContainer,
    marginBottom: 16,
  }

  return (
    <PageContainer header={{ title: '长江雨课堂导入' }}>
      {/* —— 连接段（已连接折叠为状态条；其余分态全卡展示） —— */}
      {session?.state === 'connected' ? (
        <div style={connectedBarStyle}>
          <Space size={8} wrap>
            <CheckCircleFilled style={{ color: token.colorSuccess }} />
            <Typography.Text>
              已连接
              {session.connected_at
                ? `（连接时间：${dayjs(session.connected_at).format('YYYY-MM-DD HH:mm:ss')}）`
                : ''}
            </Typography.Text>
          </Space>
          <Button danger size="small" icon={<DisconnectOutlined />} onClick={handleDisconnect}>
            断开连接
          </Button>
        </div>
      ) : (
        <ProCard
          title="长江雨课堂连接"
          headerBordered
          style={{ marginBottom: 16 }}
          extra={
            session?.state === 'connecting' ? <Tag color="processing">等待扫码确认</Tag> : undefined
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
      )}

      {/* —— 班级段（已连接时的页面主体；点班级进入独立考试列表页） —— */}
      {session?.state === 'connected' ? (
        <ProCard
          title="选择班级"
          headerBordered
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
                        {course.classrooms.map((room) => (
                          <Card
                            key={room.id}
                            size="small"
                            hoverable
                            onClick={() => handleSelectClassroom(room)}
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
                              <RightOutlined style={{ color: token.colorTextQuaternary }} />
                            </div>
                          </Card>
                        ))}
                      </Space>
                    )}
                  </Card>
                </Col>
              ))}
            </Row>
          )}
        </ProCard>
      ) : null}
    </PageContainer>
  )
}
