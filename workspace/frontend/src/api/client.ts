/**
 * API 单一出口（frontend-design.md §3）：
 * - fetch 封装：JSON 解析 → ok===false 抛 {code,message} → 页面层 message.error(err.message)
 * - 禁止各页自行 fetch；禁止引入 axios
 * - 二进制下载（export.xlsx）单独方法 downloadFile，严禁按 JSON 解析
 */

/** 业务错误：{code, message} 与后端 AppError 口径一致 */
export class ApiError extends Error {
  code: string
  status: number

  constructor(code: string, message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
  }
}

/** 统一响应成功体形状（仅取公共部分，具体 payload 见 types.ts 各接口） */
interface OkEnvelope {
  ok: true
  [key: string]: unknown
}

interface ErrEnvelope {
  ok: false
  code: string
  message: string
}

/** 判定响应体是否为统一失败包 */
function isErrEnvelope(body: unknown): body is ErrEnvelope {
  return (
    typeof body === 'object' &&
    body !== null &&
    (body as Record<string, unknown>).ok === false &&
    typeof (body as Record<string, unknown>).code === 'string' &&
    typeof (body as Record<string, unknown>).message === 'string'
  )
}

/** 通用请求选项（method/json body/表单） */
type RequestOptions = {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  /** JSON 序列化的请求体 */
  json?: unknown
  /** 原始 body（multipart 等），与 json 互斥 */
  raw?: BodyInit
  /** 额外 headers（json/raw 场景自动处理 Content-Type） */
  headers?: Record<string, string>
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', json, raw, headers } = options

  let body: BodyInit | undefined
  const mergedHeaders: Record<string, string> = { ...headers }
  if (json !== undefined) {
    body = JSON.stringify(json)
    mergedHeaders['Content-Type'] = 'application/json'
  } else if (raw !== undefined) {
    // multipart 交给浏览器自动生成 boundary，禁止手动设 Content-Type
    body = raw
  }

  let resp: Response
  try {
    resp = await fetch(path, { method, body, headers: mergedHeaders })
  } catch {
    // 网络层失败（后端未起/断网）：统一中文口径，页面层直接透出
    throw new ApiError('network_error', '无法连接服务器，请确认后端服务已启动', 0)
  }

  // 非 2xx 也按统一响应体解析（FastAPI 全局异常处理器输出 {"ok":false,...}）
  let payload: unknown = null
  const text = await resp.text()
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      // 非 JSON（如代理 502 HTML 页）：走通用失败
      payload = null
    }
  }

  if (isErrEnvelope(payload)) {
    throw new ApiError(payload.code, payload.message, resp.status)
  }
  if (!resp.ok) {
    throw new ApiError(
      'http_error',
      `请求失败（HTTP ${resp.status}）`,
      resp.status,
    )
  }
  if (payload === null || (payload as OkEnvelope).ok !== true) {
    throw new ApiError('bad_response', '响应格式异常（缺少 ok:true）', resp.status)
  }
  return payload as T
}

/** GET JSON */
export function get<T>(path: string): Promise<T> {
  return request<T>(path)
}

/** POST JSON body */
export function post<T>(path: string, json?: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', json })
}

/** PUT JSON body */
export function put<T>(path: string, json?: unknown): Promise<T> {
  return request<T>(path, { method: 'PUT', json })
}

/** PATCH JSON body */
export function patch<T>(path: string, json?: unknown): Promise<T> {
  return request<T>(path, { method: 'PATCH', json })
}

/** DELETE */
export function del<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

/**
 * multipart 上传（字段名固定 file，可选 batch_id —— §3 上传约定）。
 * File → FormData，交给 request 统一解析错误。
 */
export function upload<T>(path: string, file: File, batchId?: number): Promise<T> {
  const form = new FormData()
  form.append('file', file)
  if (batchId !== undefined) {
    form.append('batch_id', String(batchId))
  }
  return request<T>(path, { method: 'POST', raw: form })
}

/**
 * 二进制下载（GET .../export.xlsx）：blob → ObjectURL → a[download] 触发保存。
 * 不装 file-saver，手动 URL.createObjectURL（任务约定）；响应若为 JSON
 * 说明后端报错（如批次无成绩），按统一错误口径抛出。
 *
 * filename 解析（2026-11-19 增强）：preferDisposition=true 时优先从响应头
 * Content-Disposition 的 filename*=UTF-8''… 取后端名（如提交作业原文件名，
 * 含中文与原始扩展名）；解析失败退回调用方传入的 filename。
 */
export async function downloadFile(
  path: string,
  filename: string,
  preferDisposition = false,
): Promise<void> {
  let resp: Response
  try {
    resp = await fetch(path)
  } catch {
    throw new ApiError('network_error', '无法连接服务器，请确认后端服务已启动', 0)
  }

  const blob = await resp.blob()
  if (!resp.ok || (blob.type && blob.type.includes('application/json'))) {
    // 导出失败时后端回统一 JSON 错误体，解析后走常规错误路径
    const text = await blob.text()
    try {
      const body = JSON.parse(text) as unknown
      if (isErrEnvelope(body)) {
        throw new ApiError(body.code, body.message, resp.status)
      }
    } catch (e) {
      if (e instanceof ApiError) throw e
    }
    throw new ApiError('http_error', `导出失败（HTTP ${resp.status}）`, resp.status)
  }

  // RFC 5987 filename*=UTF-8''<pct-encoded> 解析（后端 export/submission 两个端点同口径）
  let finalName = filename
  if (preferDisposition) {
    const cd = resp.headers.get('Content-Disposition') ?? ''
    const m = cd.match(/filename\*=UTF-8''([^;]+)/i)
    if (m) {
      try {
        finalName = decodeURIComponent(m[1])
      } catch {
        // 编码异常退回调用方文件名
      }
    }
  }

  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = finalName
  document.body.appendChild(a)
  a.click()
  a.remove()
  // 释放 ObjectURL，避免大文件驻留内存
  URL.revokeObjectURL(url)
}
