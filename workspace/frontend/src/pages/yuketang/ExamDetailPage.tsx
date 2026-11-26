/**
 * 雨课堂·考试详情页（v0.2.0 分页重构 + P-039 条目卡视觉体系改版）：
 * 考试详情自抽屉拆为独立页（2026-11-25 用户批注「进入新的页面」链路）。
 * P-039 改版：沿用考试列表页的条目卡视觉体系（白卡 + 「考试」胶囊标签 + 大数字
 * 统计），功能逻辑零改动——
 * - 页头考试名 + 返回按钮（固定回考试列表页）改为「返回考试列表」链接 + 头部白卡
 *   （胶囊标签 + 标题 + 「批改」主蓝按钮 + 已完成/未完成/满分/主观题数大数字 +
 *   发布/截止元信息行）；「批改」按钮：无主观题禁用（防御渲染不变）；
 * - 详情内容原样搬移：题目列表（考题 HTML 转纯文本展示；无主观题给警示并透出
 *   后端 problems_note 降级文案）/ 提交统计（StatsSummary 宽松防御渲染）套白卡；
 * - 确认后 POST import → navigate 进独立导入进度页（不再抽屉内点批改）。
 * 详情为严格只读：点「批改」之前系统对长江雨课堂零数据改动（AC-V020-04）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Alert,
  App as AntdApp,
  Button,
  Descriptions,
  Skeleton,
  Space,
  Typography,
  theme,
} from 'antd'
import { ArrowLeftOutlined } from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangExamDetail, getYuketangExams } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'
import { ExamKindPill, StatNumber } from './entryPieces'
import { fmtDateTime, htmlToText, needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'
import { startImportOrExplain } from './importStart'
import type { YuketangExam, YuketangExamDetail } from '../../api/types'

/**
 * 详情统计摘要（stats_basic/stats_user 结构未实测 → 宽松防御渲染）：
 * 基本类型键逐对展示；stats_user 的 score_distribution（段:人数）展开；
 * 后端降级（{error, message}）或空数据给「暂不可用/暂无数据」，不让页面打不开。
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

/** 考试列表页经 route state 携带的考试行（缺失或 id 不符则现查 exams 兜底） */
interface ExamRouteState {
  exam?: YuketangExam
}

export default function ExamDetailPage() {
  const { classroom_id: classroomIdParam, exam_id: examIdParam } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const app = AntdApp.useApp()
  const { token } = theme.useToken()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const classroomId = parseRouteId(classroomIdParam)
  const examId = parseRouteId(examIdParam)

  const stateExam = (location.state as ExamRouteState | null)?.exam ?? null
  const [exam, setExam] = useState<YuketangExam | null>(
    stateExam && stateExam.courseware_id === examId ? stateExam : null,
  )

  const [detail, setDetail] = useState<YuketangExamDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailReconnect, setDetailReconnect] = useState(false)

  const loadDetail = useCallback(() => {
    if (classroomId === null || examId === null) return
    setDetailLoading(true)
    setDetailError(null)
    setDetailReconnect(false)
    setDetail(null)
    getYuketangExamDetail(examId, classroomId)
      .then((data) => setDetail(data))
      .catch((err) => {
        setDetailError(errText(err, '考试详情加载失败'))
        setDetailReconnect(needsReconnectOrConnect(err))
      })
      .finally(() => setDetailLoading(false))
  }, [classroomId, examId])

  useEffect(() => {
    loadDetail()
  }, [loadDetail])

  // 考试行兜底现查（装饰性基本信息；失败静默保持 null，统计列显示 '-' 不打断详情主体）
  useEffect(() => {
    if (exam !== null || classroomId === null || examId === null) return
    let alive = true
    getYuketangExams(classroomId)
      .then((exams) => {
        if (!alive) return
        setExam(exams.find((item) => item.courseware_id === examId) ?? null)
      })
      .catch(() => {
        /* 考试行拿不到就保持 null：基本信息列显示 '-' */
      })
    return () => {
      alive = false
    }
  }, [exam, classroomId, examId])

  const backToList = () => {
    navigate(classroomId !== null ? `/yuketang/classroom/${classroomId}` : '/yuketang')
  }

  /** 「批改」：确认后 POST import → 独立导入进度页（导入前全程只读，AC-V020-04） */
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

  // 题目列表降级文案（后端聚合层 problems_note：题目列表不可用时透出原因；
  // 字段未收录进前端 types——红线不动，此处局部结构断言读取，缺省不渲染）
  const problemsNote =
    detail !== null
      ? ((detail as YuketangExamDetail & { problems_note?: string | null }).problems_note ?? null)
      : null

  /** 主体内容三态（骨架 / 错误重试 / 详情），防御渲染与原抽屉一致 */
  const detailBody = detailLoading ? (
    <div style={{ background: token.colorBgContainer, borderRadius: 12, padding: 24 }}>
      <Skeleton active paragraph={{ rows: 6 }} />
    </div>
  ) : detailError ? (
    <Alert
      type="error"
      showIcon
      message={detailError}
      action={
        <Space>
          <Button size="small" onClick={loadDetail}>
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
      {/* —— 考试内容 —— */}
      <div style={{ fontSize: 16, fontWeight: 600, color: token.colorText, margin: '8px 0 12px' }}>
        考试内容
      </div>
      {detail.problems.length > 0 ? (
        detail.problems.map((p) => (
          <div
            key={p.content.ProblemID}
            style={{
              background: token.colorBgContainer,
              borderRadius: 8,
              padding: 16,
              marginBottom: 12,
            }}
          >
            <div style={{ fontSize: 14, fontWeight: 600, color: token.colorText, marginBottom: 8 }}>
              第 {p.index} 题
            </div>
            <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
              {htmlToText(p.content.Body) || '（该题无文本内容）'}
            </Typography.Paragraph>
          </div>
        ))
      ) : (
        <Alert
          type="warning"
          showIcon
          message="该考试没有主观题，无法导入批改"
          description={problemsNote || undefined}
          style={{ marginBottom: 8 }}
        />
      )}

      {/* —— 提交统计 —— */}
      <div style={{ fontSize: 16, fontWeight: 600, color: token.colorText, margin: '16px 0 12px' }}>
        提交统计
      </div>
      <div style={{ background: token.colorBgContainer, borderRadius: 12, padding: 24 }}>
        <Space direction="vertical" size={8} style={{ display: 'flex' }}>
          <StatsSummary title="统计摘要" data={detail.stats_basic} />
          <StatsSummary title="分数分布" data={detail.stats_user} />
        </Space>
      </div>

      <Typography.Paragraph type="secondary" style={{ marginTop: 16 }}>
        详情为只读展示；点「批改」之前系统对长江雨课堂零数据改动（全程只读）。
      </Typography.Paragraph>
    </>
  ) : null

  return (
    <div style={{ padding: '24px 40px' }}>
      {/* —— 返回考试列表（原 PageContainer onBack 职责） —— */}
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

      {/* —— 考试头部白卡（条目卡视觉体系：胶囊标签 + 标题 + 大数字统计 + 元信息） —— */}
      <div
        style={{
          background: token.colorBgContainer,
          borderRadius: 12,
          padding: '20px 24px',
          marginBottom: 16,
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 16,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
            <ExamKindPill text="考试" />
            <span
              style={{
                fontSize: 18,
                fontWeight: 600,
                color: token.colorText,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {exam?.title ?? `考试${examId}`}
            </span>
          </div>
          <Button
            type="primary"
            disabled={detail !== null && detail.problems.length === 0}
            onClick={handleGrade}
          >
            批改
          </Button>
        </div>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 40,
            marginTop: 16,
            flexWrap: 'wrap',
          }}
        >
          <StatNumber value={exam?.finished ?? null} label="已完成" />
          <StatNumber value={exam?.unfinished ?? null} label="未完成" />
          <StatNumber value={exam?.total_score ?? null} label="满分" />
          <StatNumber value={detail !== null ? detail.problems.length : null} label="主观题数" />
        </div>
        <div style={{ marginTop: 12, fontSize: 13, color: token.colorTextSecondary }}>
          发布时间：{fmtDateTime(exam?.create_time)} · 截止时间：
          {exam?.deadline ? fmtDateTime(exam.deadline) : '未设置'}
        </div>
      </div>

      {detailBody}
    </div>
  )
}
