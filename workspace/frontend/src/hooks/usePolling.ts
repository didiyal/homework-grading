/**
 * 定时轮询启停（architecture.md §5.1「hooks 层」）：
 * ProgressPage 原实现有**两条启动路径**——startPolling（stop → 拉一次 → 挂表）
 * 与首进 effect 自己 setInterval（漏 stopPolling 前置、首拉与 pollOnce 重复、
 * 拉到非 running 不停表）；2000 毫秒硬编码三处。收敛于此。
 *
 * 约定：
 * - 每次 tick 先取数 → onData → shouldContinue 为假即停表（终态自停）；
 * - 取数抛错 → onError（若给）→ 停表（防网络抖动抖出请求风暴）；
 * - 卸载由 hook 内部统一 clearInterval（v0.1.0 §3 红线不放松）；
 * - start() 幂等：先清旧表再拉首帧，避免双定时器；
 * - fetcher/onData/shouldContinue 存 ref，调用方无需为稳定引用包 useCallback。
 */
import { useCallback, useEffect, useRef } from 'react'

/** 默认轮询间隔（前端文案 `每 2 秒自动刷新` 亦取此值，消灭第三处硬编码） */
export const DEFAULT_POLL_INTERVAL_MS = 2000

export interface UsePollingOptions<T> {
  /** 轮询间隔毫秒，默认 DEFAULT_POLL_INTERVAL_MS */
  intervalMs?: number
  /** 返回 false 即停止轮询（如批次已离开 running） */
  shouldContinue: (data: T) => boolean
  onData: (data: T) => void
  onError?: (err: unknown) => void
  /** 挂载即开始（用于「进入页面时批次已在跑」的自动接管） */
  autoStartOnMount?: boolean
}

export interface UsePollingResult {
  /** 开始轮询（先停旧表，立即拉首帧，再挂定时器） */
  start: () => void
  /** 停止轮询并清句柄（卸载时 hook 内部同样调用） */
  stop: () => void
  /** 手动拉一次（不停表；终态/失败时按同一规则自停） */
  refresh: () => Promise<void>
}

export function usePolling<T>(
  fetcher: () => Promise<T>,
  opts: UsePollingOptions<T>,
): UsePollingResult {
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  // 卸载后不再回调（避免在已卸载组件的 setState / 弹窗）
  const aliveRef = useRef(true)

  // 回调与取数函数走 ref：调用方每次渲染重传新闭包也不重启定时器
  const fetcherRef = useRef(fetcher)
  const optsRef = useRef(opts)
  fetcherRef.current = fetcher
  optsRef.current = opts

  const stop = useCallback(() => {
    if (timerRef.current !== null) {
      clearInterval(timerRef.current)
      timerRef.current = null
    }
  }, [])

  /** 单次 tick：取数 → onData → 判定是否继续；异常 → onError + 停表 */
  const tick = useCallback(async () => {
    try {
      const data = await fetcherRef.current()
      if (!aliveRef.current) return
      optsRef.current.onData(data)
      if (!optsRef.current.shouldContinue(data)) stop()
    } catch (err) {
      if (!aliveRef.current) return
      stop()
      optsRef.current.onError?.(err)
    }
  }, [stop])

  const start = useCallback(() => {
    stop() // 幂等：先清旧表（原首进 effect 漏的正是这一步）
    void tick()
    timerRef.current = setInterval(() => void tick(), optsRef.current.intervalMs ?? DEFAULT_POLL_INTERVAL_MS)
  }, [stop, tick])

  const refresh = useCallback(async () => {
    await tick()
  }, [tick])

  const autoStart = opts.autoStartOnMount ?? false
  useEffect(() => {
    aliveRef.current = true
    if (autoStart) start()
    return () => {
      aliveRef.current = false
      stop() // 卸载必须 clearInterval
    }
  }, [autoStart, start, stop])

  return { start, stop, refresh }
}
