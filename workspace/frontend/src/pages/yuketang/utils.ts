/**
 * 雨课堂三页共享工具（v0.2.0 分页重构：自 YuketangPage 原样搬移）。
 * 页面拆分后连接/考试/详情/导入四段不再同居一文件，纯函数与判定收敛于此。
 */
import dayjs from 'dayjs'
import { ErrorCode } from '../../shared/constants'
import { isApiErrorCode } from '../../shared/errorMessage'

/** 考题 HTML → 纯文本（后端 importer.html_to_text 的展示用轻量版；DOMParser 不执行脚本） */
export function htmlToText(html: string | null | undefined): string {
  if (!html) return ''
  const withBreaks = html
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|tr|h[1-6])>/gi, '\n')
  const doc = new DOMParser().parseFromString(withBreaks, 'text/html')
  return (doc.body.textContent ?? '')
    .replace(/\u00a0/g, ' ')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join('\n')
}

/** 时间展示：可解析的日期串格式化，其余原样透出（长江雨课堂字段格式不假设） */
export function fmtDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const d = dayjs(value)
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm') : value
}

/** 会话失效判定（AC-V020-02：失效必须给「重新扫码连接」入口） */
export function needsReconnect(err: unknown): boolean {
  return isApiErrorCode(err, ErrorCode.yuketangSessionExpired)
}

/**
 * 子页数据加载失败的「回连接页自救」判定：会话失效或尚未连接均回 /yuketang
 * 重走扫码（连接 UI 单源在连接页；子页不再内嵌二维码）。
 */
export function needsReconnectOrConnect(err: unknown): boolean {
  return (
    isApiErrorCode(err, ErrorCode.yuketangSessionExpired) ||
    isApiErrorCode(err, ErrorCode.yuketangNotConnected)
  )
}

/** 路由参数 → 数字 id（非正整数视为无效，调用方给参数错误兜底态） */
export function parseRouteId(raw: string | undefined): number | null {
  const n = Number(raw)
  return Number.isInteger(n) && n > 0 ? n : null
}
