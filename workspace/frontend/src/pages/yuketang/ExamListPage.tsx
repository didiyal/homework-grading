/**
 * 雨课堂·考试列表页（v0.2.0 分页重构：/yuketang/classroom/:classroom_id）。
 * 2026-11-25 用户批注「选择班级是进入新的页面，类似雨课堂一样」→ 班级/考试/详情/
 * 导入自 YuketangPage 单页三段拆为独立路由，本页承接考试段原逻辑：
 * - 页头班级名 + 返回按钮（固定回 /yuketang 连接页）；
 * - 班级名优先取首页 route state（YuketangClassroom），缺失时现查 GET classes 兜底；
 * - 表格列与交互原样搬移：名称/发布/截止/完成/未完成/满分/详情；点行或「详情」
 *   → navigate 进考试详情独立页（exam 行经 state 携带，详情页缺失时现查兜底）；
 * - 会话失效/尚未连接给「重新扫码连接」：清凭证 → 重新发起扫码 → 回连接页展示
 *   二维码（AC-V020-02 自救路径，连接 UI 单源在 /yuketang）。
 */
import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Empty, Skeleton, Space, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { ReloadOutlined } from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangClasses, getYuketangExams } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'
import { fmtDateTime, needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'
import type { YuketangClassroom, YuketangExam } from '../../api/types'

/** 首页点班级时经 route state 携带的班级信息（缺失或 id 不符则现查兜底） */
interface ClassroomRouteState {
  classroom?: YuketangClassroom
}

export default function ExamListPage() {
  const { classroom_id: classroomIdParam } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const classroomId = parseRouteId(classroomIdParam)

  const stateClassroom = (location.state as ClassroomRouteState | null)?.classroom ?? null
  const [classroomName, setClassroomName] = useState<string | null>(
    stateClassroom && stateClassroom.id === classroomId ? stateClassroom.name : null,
  )

  const [exams, setExams] = useState<YuketangExam[] | null>(null)
  const [examsLoading, setExamsLoading] = useState(false)
  const [examsError, setExamsError] = useState<string | null>(null)
  const [examsReconnect, setExamsReconnect] = useState(false)

  const loadExams = useCallback(() => {
    if (classroomId === null) return
    setExamsLoading(true)
    setExamsError(null)
    setExamsReconnect(false)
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

  // 班级名兜底现查（装饰性信息：失败静默落参数名兜底，不打断考试列表主体）
  useEffect(() => {
    if (classroomName !== null || classroomId === null) return
    let alive = true
    getYuketangClasses()
      .then((courses) => {
        if (!alive) return
        const room = courses.flatMap((course) => course.classrooms).find((r) => r.id === classroomId)
        setClassroomName(room?.name ?? `班级 ${classroomId}`)
      })
      .catch(() => {
        if (alive) setClassroomName(`班级 ${classroomId}`)
      })
    return () => {
      alive = false
    }
  }, [classroomName, classroomId])

  /** 点行或「详情」→ 考试详情独立页（exam 行经 state 携带，省一次列表现查） */
  const openExam = (exam: YuketangExam) => {
    if (classroomId === null) return
    navigate(`/yuketang/classroom/${classroomId}/exam/${exam.courseware_id ?? exam.id}`, { state: { exam } })
  }

  const examColumns: ColumnsType<YuketangExam> = [
    {
      title: '考试名称',
      dataIndex: 'title',
      render: (_, record) => <a onClick={() => openExam(record)}>{record.title ?? `考试${record.id}`}</a>,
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
      render: (_, record) => <a onClick={() => openExam(record)}>详情</a>,
    },
  ]

  if (classroomId === null) {
    return (
      <PageContainer header={{ title: '考试列表', onBack: () => navigate('/yuketang') }}>
        <ProCard headerBordered>
          <Alert
            type="error"
            showIcon
            message="班级参数无效"
            description="请从长江雨课堂页重新选择班级进入。"
          />
        </ProCard>
      </PageContainer>
    )
  }

  return (
    <PageContainer
      header={{
        title: classroomName ?? `班级 ${classroomId}`,
        onBack: () => navigate('/yuketang'),
      }}
    >
      <ProCard
        title="考试列表"
        headerBordered
        extra={
          <Button icon={<ReloadOutlined />} onClick={loadExams}>
            刷新
          </Button>
        }
      >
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
          <Table<YuketangExam>
            rowKey="id"
            columns={examColumns}
            dataSource={exams}
            pagination={exams.length > 8 ? { pageSize: 8 } : false}
            size="middle"
            onRow={(record) => ({
              onClick: () => openExam(record),
              style: { cursor: 'pointer' },
            })}
          />
        )}
      </ProCard>
    </PageContainer>
  )
}
