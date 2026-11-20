/**
 * 上传/删除材料端点层（architecture.md §5.1）。
 */
import { del, upload } from './client'
import type { DeleteMaterialResult, UploadResult } from './types'

/** 材料类型（三槽位） */
export type MaterialKind = 'assignment' | 'submissions' | 'roster'

/** 三材料上传端点（POST /api/uploads/{kind}，字段名 file + 可选 batch_id） */
export function uploadMaterial(
  kind: MaterialKind,
  file: File,
  batchId?: number,
): Promise<UploadResult> {
  return upload<UploadResult>(`/api/uploads/${kind}`, file, batchId)
}

/** DELETE /api/uploads/{batch_id}/{kind}：删除某一材料（running 回 409） */
export function deleteMaterial(
  batchId: string | number,
  kind: MaterialKind,
): Promise<DeleteMaterialResult> {
  return del<DeleteMaterialResult>(`/api/uploads/${batchId}/${kind}`)
}
