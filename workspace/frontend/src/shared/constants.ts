/**
 * 跨页共享常量（architecture.md §5.1「shared 层」）：错误码等与 UI 无关的字面量。
 * 禁令：不依赖 React；不放单页局部常量（防「常量垃圾场」）。
 */

/** 后端 AppError 业务错误码（与 backend app/errors.py 各 raise 点一一对应） */
export const ErrorCode = {
  contractNotConfirmed: 'contract_not_confirmed',
  batchAlreadyRunning: 'batch_already_running',
  submissionFileMissing: 'submission_file_missing',
  scoreOutOfRange: 'score_out_of_range',
  invalidBatchName: 'invalid_batch_name',
  materialsMissing: 'materials_missing',
} as const

export type ErrorCode = (typeof ErrorCode)[keyof typeof ErrorCode]
