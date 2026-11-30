/**
 * 雨课堂试卷预览页（P-041 建页 / P-042 提速+缓存）：
 * - 数据走轻端点 getYuketangExamPaper（后端只调 1 个雨课堂请求 subj_problem_list，
 *   不再触发详情聚合的全班 stats_user 分页串行）；
 * - 读取优先级：路由 state.problems（详情页跳入）→ sessionStorage 缓存 → 网络。
 *   命中缓存立即渲染（无全屏骨架）并后台静默 SWR 刷新：网络回来替换内容，
 *   失败保留缓存 + 右上角 Message 轻提示；未命中才骨架屏 + 网络；
 * - 缓存 key=ykt:paper:v1:{classroomId}:{examId}，记录 {problems, examTitle,
 *   fetchedAt}，仅本会话有效（关标签页自动清，不设过期：考题是已发布静态数据）；
 * - 标题区「刷新」按钮跳过缓存强制重拉；标题仍走 getYuketangExams 装饰性补全，
 *   拿到后并入同一条缓存记录；
 * - sessionStorage 异常（隐私模式/JSON 损坏）try/catch 降级纯网络，不白屏；
 * - 每题一张白卡，展示题号、中文题型与原始考题 HTML；HTML 只放进 sandbox="" 的
 *   iframe srcDoc：不执行脚本、不污染全站样式，图片仍可加载；额外 CSP 禁脚本/
 *   表单/网络媒体，仅放行图片、内联样式与字体。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { Alert, App as AntdApp, Button, Empty, Skeleton, Space, theme, Typography } from 'antd'
import { ArrowLeftOutlined, ReloadOutlined } from '@ant-design/icons'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { getYuketangExamPaper, getYuketangExams, readCachedYuketangExams } from '../../api/yuketang'
import type { YuketangProblem } from '../../api/types'
import { errText } from '../../shared/errorMessage'
import { needsReconnectOrConnect, parseRouteId } from './utils'
import { useReconnectToHome } from './useReconnectToHome'

interface ExamPaperRouteState {
  examTitle?: string | null
  problems?: YuketangProblem[]
}

/** sessionStorage 缓存记录形状（与任务卡 P-042 约定一致，改结构需 bump key 版本号） */
interface CachedPaper {
  problems: YuketangProblem[]
  examTitle: string
  fetchedAt: number
}

function paperCacheKey(classroomId: number, examId: number): string {
  return `ykt:paper:v1:${classroomId}:${examId}`
}

/** 读缓存：任何异常（隐私模式配额/JSON 损坏/形状不对）一律视为未命中，降级纯网络。 */
function readPaperCache(key: string): CachedPaper | null {
  try {
    const raw = window.sessionStorage.getItem(key)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (parsed && typeof parsed === 'object') {
      const rec = parsed as Partial<CachedPaper>
      if (Array.isArray(rec.problems) && typeof rec.examTitle === 'string') {
        return {
          problems: rec.problems as YuketangProblem[],
          examTitle: rec.examTitle,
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
function writePaperCache(key: string, record: CachedPaper): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify(record))
  } catch {
    // 缓存不可用就纯网络模式，不打断渲染
  }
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
  const { message } = AntdApp.useApp()
  const { token } = theme.useToken()
  const { reconnecting, reconnectToHome } = useReconnectToHome()

  const routeState = location.state as ExamPaperRouteState | null
  const stateTitle = typeof routeState?.examTitle === 'string' ? routeState.examTitle : null
  const stateProblems = Array.isArray(routeState?.problems) ? routeState.problems : null

  // 首帧就尝试用缓存做初始值：命中时零骨架闪现（路由 state 优先于缓存）。
  const [initialRecord] = useState<CachedPaper | null>(() => {
    if (classroomId === null || examId === null || stateProblems !== null) return null
    return readPaperCache(paperCacheKey(classroomId, examId))
  })
  const [problems, setProblems] = useState<YuketangProblem[] | null>(
    stateProblems ?? initialRecord?.problems ?? null,
  )
  const [examTitle, setExamTitle] = useState(stateTitle ?? initialRecord?.examTitle ?? '')
  // 仅未命中任何本地数据（无 state / 无缓存）时首屏才挂全屏骨架
  const [initialLoading, setInitialLoading] = useState(
    stateProblems === null && initialRecord === null && classroomId !== null && examId !== null,
  )
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [needReconnect, setNeedReconnect] = useState(false)
  const [paperNote, setPaperNote] = useState<string | null>(null)

  // 最新标题镜像给网络回写缓存用（避免 refresh useCallback 随标题变化重建）
  const titleRef = useRef(examTitle)
  useEffect(() => {
    titleRef.current = examTitle
  }, [examTitle])

  // 在途请求序号：换考试/卸载/新发请求时旧响应一律作废，防止乱序覆盖
  const requestSeqRef = useRef(0)

  /**
   * 拉取试卷。silent=true（缓存命中后的 SWR / 手动刷新且已有内容）：
   * 只转按钮 loading，失败保留当前内容 + 右上角轻提示；
   * silent=false（未命中冷启动/全屏错误态重试）：全屏骨架 + 全屏错误兜底。
   */
  const refresh = useCallback(
    async (silent: boolean) => {
      if (classroomId === null || examId === null) return
      const seq = ++requestSeqRef.current
      if (silent) {
        setRefreshing(true)
      } else {
        setInitialLoading(true)
        setError(null)
        setNeedReconnect(false)
        setPaperNote(null)
      }
      try {
        const data = await getYuketangExamPaper(examId, classroomId)
        if (seq !== requestSeqRef.current) return
        setProblems(data.problems)
        setPaperNote(data.note ?? null)
        writePaperCache(paperCacheKey(classroomId, examId), {
          problems: data.problems,
          examTitle: titleRef.current,
          fetchedAt: Date.now(),
        })
      } catch (err) {
        if (seq !== requestSeqRef.current) return
        if (silent) {
          // SWR 失败：缓存/已显示内容继续挂着，只做轻提示，不弹全屏错误盖内容
          message.warning(`刷新失败：${errText(err, '试卷内容加载失败')}，已保留当前内容`)
        } else {
          setProblems(null)
          setError(errText(err, '试卷内容加载失败'))
          setNeedReconnect(needsReconnectOrConnect(err))
        }
      } finally {
        if (seq === requestSeqRef.current) {
          setInitialLoading(false)
          setRefreshing(false)
        }
      }
    },
    [classroomId, examId, message],
  )

  // 解析数据源（路由 state → 缓存 → 网络）；initialRecord 已保证缓存命中首帧无骨架。
  useEffect(() => {
    if (classroomId === null || examId === null) return
    const key = paperCacheKey(classroomId, examId)

    if (stateProblems) {
      // 详情页带 problems 跳入：题目刚从详情聚合拿到，不再发请求；预热/覆盖缓存（含标题）
      const existing = readPaperCache(key)
      writePaperCache(key, {
        problems: stateProblems,
        examTitle: stateTitle ?? existing?.examTitle ?? '',
        fetchedAt: Date.now(),
      })
      return () => {
        requestSeqRef.current += 1
      }
    }

    // RoutedPage 按 pathname 整体重挂载：命中缓存时初始 state 已是缓存内容（零骨架、
    // 标题也已就位），这里只负责后台 SWR；未命中时初始 state 已挂骨架，走冷启动网络。
    // refresh 在首个 await 前会同步置 loading——推到宏任务发起，避免 effect 内
    // 同步 setState 级联渲染（本文件旧版 loadProblems 同口径）。
    const cached = readPaperCache(key)
    const silent = cached !== null
    const timer = window.setTimeout(() => {
      void refresh(silent)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      requestSeqRef.current += 1
    }
  }, [classroomId, examId, stateProblems, stateTitle, refresh])

  // 标题只是装饰信息：先吃考试清单会话缓存瞬时显示，本地无真实标题时才查网络补全，
  // 失败不影响试卷正文；拿到后并入同一条缓存记录（题目先到/后到两种时序都兼容）。
  useEffect(() => {
    if (classroomId === null || examId === null) return
    if (!examTitle) {
      const cachedTitle =
        readCachedYuketangExams(classroomId)?.find((item) => item.courseware_id === examId)
          ?.title ?? ''
      if (cachedTitle) setExamTitle(cachedTitle)
    }
    if (examTitle) return
    let alive = true
    getYuketangExams(classroomId)
      .then((exams) => {
        if (!alive) return
        const exam = exams.find((item) => item.courseware_id === examId)
        const title = exam?.title ?? ''
        if (!title) return
        setExamTitle(title)
        const key = paperCacheKey(classroomId, examId)
        const cached = readPaperCache(key)
        if (cached) writePaperCache(key, { ...cached, examTitle: title })
      })
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [examTitle, classroomId, examId])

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
  // 已有内容时手动刷新走静默态（保留内容）；无内容（错误态）等同重试走全屏态
  const onManualRefresh = () => {
    void refresh(problems !== null)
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
        <Space size={8} align="center">
          <Typography.Text type="secondary">试卷预览</Typography.Text>
          <Button
            type="link"
            size="small"
            icon={<ReloadOutlined />}
            loading={refreshing}
            disabled={initialLoading}
            onClick={onManualRefresh}
            style={{ padding: 0, height: 'auto', fontSize: 13 }}
          >
            刷新
          </Button>
        </Space>
      </div>

      {initialLoading ? (
        <div style={cardStyle}>
          <Skeleton active paragraph={{ rows: 8 }} />
        </div>
      ) : error && problems === null ? (
        <Alert
          type="error"
          showIcon
          message={error}
          action={
            <Space>
              <Button size="small" onClick={() => void refresh(false)}>
                重试
              </Button>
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
          <Empty description={paperNote || '该考试暂无主观题内容'} />
        </div>
      )}
    </div>
  )
}
