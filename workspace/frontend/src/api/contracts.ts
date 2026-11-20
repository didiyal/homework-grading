/**
 * 契约端点层（architecture.md §5.1）：URL 与响应解包集中在此。
 */
import { get, post, put } from './client'
import type { Contract, ContractForm } from './types'

/** GET /api/contracts/{id}：读取契约（未配置时后端回默认值） */
export function getContract(id: string | number): Promise<Contract> {
  return get<Contract>(`/api/contracts/${id}`)
}

/** PUT /api/contracts/{id}：写契约 + LLM 合并（同步 ~10s，调用方负责 loading 锁） */
export function putContract(
  id: string | number,
  form: ContractForm,
): Promise<Contract> {
  return put<Contract>(`/api/contracts/${id}`, form)
}

/** POST /api/contracts/{id}/confirm：二次确认门（FR-09） */
export function confirmContract(id: string | number): Promise<void> {
  return post<{ ok: true }>(`/api/contracts/${id}/confirm`).then(() => undefined)
}
