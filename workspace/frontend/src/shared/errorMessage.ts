/**
 * 错误文案单源（architecture.md §5.1「shared 层」）：
 * 页面层统一走 errText(err, fallback)，消灭 22 处
 * `err instanceof Error ? err.message : 'xxx失败'` 的逐字重复。
 */
import { ApiError } from '../api/client'
import type { ErrorCode } from './constants'

/** 取错误人读文案：ApiError/Error 用其 message，其余（未知抛掷物）用 fallback。 */
export function errText(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message
  if (err instanceof Error) return err.message
  return fallback
}

/** 业务错误码判定（编译期受保护；替代 `err as Error & { code?: string }` 逃逸断言）。 */
export function isApiErrorCode(err: unknown, code: ErrorCode): boolean {
  return err instanceof ApiError && err.code === code
}
