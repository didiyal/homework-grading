/**
 * 雨课堂试卷预览页（P-041）：
 * - 从考试详情页带 problems/examTitle 进入时直接展示；直接 URL 进入时自行调
 *   getYuketangExamDetail 拉取 problems，并尝试从考试列表补考试标题；
 * - 每题一张白卡，展示题号、中文题型与原始考题 HTML；
 * - HTML 只放进 sandbox="" 的 iframe srcDoc：不执行脚本、不污染全站样式，图片仍可加载；
 *   额外 CSP 禁脚本/表单/网络媒体，仅放行图片、内联样式与字体。
 */
import { useCallback, useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
import { Alert, Button, Empty, Skeleton, Space, theme, Typography } from 'antd'
import { ArrowLeftOutlined } from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangExamDetail, getYuketangExams } from '../../api/yuketang'
import type { YuketangProblem } from '../../api/types'
import { errText } from '../../shared/errorMessage'
import { needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'

interface ExamPaperRouteState {
  examTitle?: string | null
  problems?: YuketangProblem[]
}

/** 雨课堂题型代码 → 中文；未识别的原值直接展示，完全缺失时显示「题目」。 */
const PROBLEM_TYPE_LABELS: Record<string, string> = {
  ShortAnswer: '主观题',
  Subjective: '主观题',
  Essay: '问答题',
}

function problemTypeLabel(type: string | null): string {
  const normalized = type?.trim() ?? ''
  const mapped = PROBLEM_TYPE_LABELS[normalized]
  if (mapped) return mapped
  return normalized || '题目'
}

/** iframe 内文档只使用主题 token 注入的文字/背景色，原题 HTML 不作 dangerouslySetInnerHTML。 */
function problemDocument(body: string, textColor: string, background: string): string {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; object-src 'none'; form-action 'none'; img-src http: https: data: blob:; style-src 'unsafe-inline'; font-src http: https: data:">
<style>
  * { box-sizing: border-box; }
  body { margin: 0; padding: 20px; color: ${textColor}; background: ${background}; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; font-size: 14px; line-height: 1.75; overflow-wrap: anywhere; }
  img, video, table { max-width: 100%; }
  img { height: auto; }
  p:first-child { margin-top: 0; }
  p:last-child { margin-bottom: 0; }
</style>
</head>
<body>${body}</body>
</html>`
}

export default function ExamPaperPage() {
  const { classroom_id: classroomIdParam, exam_id: examIdParam } = useParams()
  const classroomId = parseRouteId(classroomIdParam)
  const examId = parseRouteId(examIdParam)
  const navigate = useNavigate()
  const location = useLocation()
  const { token } = theme.useToken()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const routeState = location.state as ExamPaperRouteState | null
  const stateProblems = Array.isArray(routeState?.problems) ? routeState.problems : null
  const [problems, setProblems] = useState<YuketangProblem[] | null>(stateProblems)
  const [loading, setLoading] = useState(stateProblems === null)
  const [error, setError] = useState<string | null>(null)
  const [needReconnect, setNeedReconnect] = useState(false)
  const [examTitle, setExamTitle] = useState(routeState?.examTitle ?? '')

  const loadProblems = useCallback(() => {
    if (classroomId === null || examId === null) return
    setLoading(true)
    setError(null)
    setNeedReconnect(false)
    getYuketangExamDetail(examId, classroomId)
      .then((detail) => setProblems(detail.problems))
      .catch((err) => {
        setError(errText(err, '试卷内容加载失败'))
        setNeedReconnect(needsReconnectOrConnect(err))
      })
      .finally(() => setLoading(false))
  }, [classroomId, examId])

  // 路由 state 有题目时省一次详情请求；直接 URL/刷新时没有 state，必须自行拉取。
  useEffect(() => {
    if (stateProblems !== null) return
    // 加载函数会同步置 loading；推到宏任务避免 effect 内同步 setState 级联渲染。
    const timer = window.setTimeout(loadProblems, 0)
    return () => window.clearTimeout(timer)
  }, [loadProblems, stateProblems])

  // 标题只是装饰信息：直连时尝试补全，失败不影响试卷正文。
  useEffect(() => {
    if (examTitle || classroomId === null || examId === null) return
    let alive = true
    getYuketangExams(classroomId)
      .then((exams) => {
        if (!alive) return
        const exam = exams.find((item) => item.courseware_id === examId)
        setExamTitle(exam?.title ?? `考试${examId}`)
      })
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [classroomId, examId, examTitle])

  if (classroomId === null || examId === null) {
    return (
      <div style={{ padding: '24px 40px' }}>
        <Alert type="error" showIcon message="试卷参数无效" description="请从考试详情页重新进入。" />
      </div>
    )
  }

  const cardStyle: CSSProperties = {
    background: token.colorBgContainer,
    borderRadius: token.borderRadiusLG,
    padding: 20,
    marginBottom: 16,
  }
  const backToDetail = () => {
    navigate(`/yuketang/classroom/${classroomId}/exam/${examId}`)
  }

  return (
    <div style={{ padding: '24px 40px' }}>
      <div style={{ marginBottom: 12 }}>
        <Button
          type="link"
          icon={<ArrowLeftOutlined />}
          onClick={backToDetail}
          style={{ padding: 0, height: 'auto', fontSize: 13 }}
        >
          返回考试详情
        </Button>
      </div>
      <div style={{ marginBottom: 20 }}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          {examTitle || `考试${examId}`}
        </Typography.Title>
        <Typography.Text type="secondary">试卷预览</Typography.Text>
      </div>

      {loading ? (
        <div style={cardStyle}>
          <Skeleton active paragraph={{ rows: 8 }} />
        </div>
      ) : error ? (
        <Alert
          type="error"
          showIcon
          message={error}
          action={
            <Space>
              <Button size="small" onClick={loadProblems}>重试</Button>
              {needReconnect ? (
                <Button size="small" type="primary" loading={reconnecting} onClick={reconnectToHome}>
                  重新扫码连接
                </Button>
              ) : null}
            </Space>
          }
        />
      ) : problems && problems.length > 0 ? (
        problems.map((problem) => {
          const body = problem.content.Body?.trim() ?? ''
          return (
            <section key={`${problem.content.ProblemID}-${problem.index}`} style={cardStyle}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  flexWrap: 'wrap',
                  marginBottom: 12,
                }}
              >
                <Typography.Text strong style={{ fontSize: 16 }}>
                  第 {problem.index} 题
                </Typography.Text>
                <Typography.Text type="secondary">
                  {problemTypeLabel(problem.content.Type)}
                </Typography.Text>
              </div>
              {body ? (
                <iframe
                  title={`第 ${problem.index} 题考题内容`}
                  srcDoc={problemDocument(body, token.colorText, token.colorBgContainer)}
                  sandbox=""
                  style={{
                    display: 'block',
                    width: '100%',
                    height: 360,
                    border: `1px solid ${token.colorBorderSecondary}`,
                    borderRadius: token.borderRadius,
                    background: token.colorBgContainer,
                  }}
                />
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本题无正文" />
              )}
            </section>
          )
        })
      ) : (
        <div style={cardStyle}>
          <Empty description="该考试暂无主观题内容" />
        </div>
      )}
    </div>
  )
}
