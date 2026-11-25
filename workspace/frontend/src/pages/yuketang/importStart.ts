/**
 * 发起雨课堂导入的单源封装（原 YuketangPage.startImport 迁移）：POST import →
 * 成功回 batch_id（调用方跳 /yuketang/import/{batch_id}）；失败按错误码分诊——
 * 防重复门（yuketang_import_exists，FR-V020-06：重复导入明确提示 + 去批次列表
 * 引导，不静默生成重复批次）、限并发门（yuketang_import_running）、其余报错。
 * 调用方：考试详情页「批改」确认、导入进度页失败「重新导入」。
 */
import type { App as AntdAppType } from 'antd'
import { startYuketangImport } from '../../api/yuketang'
import { ErrorCode } from '../../shared/constants'
import { errText, isApiErrorCode } from '../../shared/errorMessage'

/** AntdApp.useApp() 上下文 + 路由跳转（防重复引导「去批次列表」用） */
type AppUi = ReturnType<typeof AntdAppType.useApp> & { navigate: (path: string) => void }

export async function startImportOrExplain(
  classroomId: number,
  examId: number,
  ui: AppUi,
): Promise<number | null> {
  try {
    const res = await startYuketangImport(classroomId, examId)
    ui.message.success('导入已开始')
    return res.batch_id
  } catch (err) {
    if (isApiErrorCode(err, ErrorCode.yuketangImportExists)) {
      // 防重复门（FR-V020-06：重复导入明确提示，不静默生成重复批次）
      ui.modal.warning({
        title: '不能重复导入',
        content: `${errText(err, '该考试已存在导入批次')}。可前往批次列表查看既有批次；若是失败批次，删除后即可重新导入。`,
        okText: '去批次列表',
        cancelText: '关闭',
        onOk: () => ui.navigate('/batches'),
      })
    } else if (isApiErrorCode(err, ErrorCode.yuketangImportRunning)) {
      ui.message.warning(errText(err, '已有导入任务进行中，请稍候再发起'))
    } else {
      ui.message.error(errText(err, '发起导入失败'))
    }
    return null
  }
}
