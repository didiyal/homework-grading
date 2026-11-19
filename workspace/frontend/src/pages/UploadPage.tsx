/**
 * 页 1 上传页（frontend-design.md §4）：
 * PageContainer + ProCard 三栏 + 3×Upload.Dragger（accept/beforeUpload 校验按 §4；
 * customRequest 走 client；fileList 受控回显——刷新后从 GET /api/batches/{id} 的
 * materials 回显已有材料）+ Steps 共享组件（当前=第 1 段）+ 底部按钮（三材料齐备才亮）
 * → POST /api/batches（门闩）→ 跳契约页。
 *
 * 「新建批次」入口（/batches/new/upload）：
 * id=new 时三槽初始为「可传」空态（2026-11-17 修补：此前初始值 undefined 被
 * alreadyBound 口径误判成「已上传」，三槽全灰且门闩残留旧批次 id）；第一份材料
 * 上传不带 batch_id，后端自动建批次（POST /api/uploads/* 可选 batch_id 语义）。
 *
 * 连续上传竞态修补（2026-11-18）：new 流程内**不再 replaceState 改地址**（方案 A1）。
 * 此前首传成功即把 URL 换成 /batches/{id}/upload，路由层 key=参数 JSON 导致整页
 * 立即重挂载：后续拖拽落在重挂载后的新实例上，此时 batchId state 仍为 null，
 * 上传不带 batch_id → 后端「无 batch_id 自动建批」→ 三份材料散落三个批次。
 * 现改为：
 * - batchIdRef（useRef）承载「new 流程已建立的批次号」，首传成功写入；
 * - establishingRef（共享 promise）：后续上传若首传仍在途，await 它排队，
 *   拿到真实 batch_id 后再发请求——无论用户以什么节奏拖文件，三份必落同一批次；
 * - 地址栏保持 /batches/new/upload 直到门闩成功 navigate 进契约页（那次
 *   重挂载无害——上传已全部完成）。
 *
 * id 参数变化（如 /batches/11/upload → /batches/new/upload）：路由层用 key 强制
 * 重挂载（main.tsx RoutedPage，key 按 pathname 语义），本组件实例天然全新，
 * 无状态残留。
 *
 * 已上传槽位（2026-11-17 新增）：extra 区提供「删除」按钮（Popconfirm 二次确认），
 * 调 DELETE /api/uploads/{batch_id}/{kind} 清后端材料，成功后 loadBatch 刷新槽位
 * 为可传态；批次 running 时按钮禁用（批改中删材料会崩管线）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CheckCircleFilled, CloudUploadOutlined } from '@ant-design/icons'
import {
  App as AntdApp,
  Button,
  Popconfirm,
  Spin,
  Tooltip,
  Typography,
  Upload,
} from 'antd'
import type { UploadChangeParam, UploadFile } from 'antd/es/upload'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { useNavigate, useParams } from 'react-router-dom'
import StepBar from '../components/StepBar'
import { del, get, post, upload } from '../api/client'
import type {
  BatchDetail,
  CreateBatchResult,
  DeleteMaterialResult,
  UploadResult,
} from '../api/types'

/** 三材料槽位配置：端点/accept/大小上限/文案（§4 校验口径） */
interface Slot {
  key: 'assignment' | 'submissions' | 'roster'
  endpoint: '/api/uploads/assignment' | '/api/uploads/submissions' | '/api/uploads/roster'
  accept: string
  label: string
  hint: string
  maxSizeMB: number
  /** beforeUpload 扩展名白名单（小写比较） */
  exts: string[]
}

const SLOTS: Slot[] = [
  {
    key: 'assignment',
    endpoint: '/api/uploads/assignment',
    accept: '.docx,.pdf,.md,.txt',
    label: '作业要求',
    hint: 'docx / pdf / md / txt 单文件',
    maxSizeMB: 200,
    exts: ['.docx', '.pdf', '.md', '.txt'],
  },
  {
    key: 'submissions',
    endpoint: '/api/uploads/submissions',
    accept: '.zip',
    label: '学生提交包',
    hint: 'zip 单包（包内文件名尽力解析「学号-姓名」）',
    maxSizeMB: 200,
    exts: ['.zip'],
  },
  {
    key: 'roster',
    endpoint: '/api/uploads/roster',
    accept: '.xlsx',
    label: '花名册',
    hint: 'xlsx 单文件（学号、姓名两列）',
    maxSizeMB: 200,
    exts: ['.xlsx'],
  },
]

export default function UploadPage() {
  // :id 可能是数字或 'new'（新建批次入口）
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { message } = AntdApp.useApp()

  // 'new' → 上传第一份材料后由后端自动建批，此处暂存真实 batchId
  const isNew = id === 'new'
  const [batchId, setBatchId] = useState<number | null>(isNew ? null : Number(id))
  const [batchName, setBatchName] = useState<string>('')
  const [batchStatus, setBatchStatus] = useState<string | null>(null)
  const [loading, setLoading] = useState(!isNew)
  const [loadError, setLoadError] = useState<string | null>(null)

  // 三材料槽位的受控 fileList：undefined=后端已有材料（置灰可删）；
  // 空数组=可传；new 流程初始即全空可传（修补：不再误判成已上传）
  const [fileLists, setFileLists] = useState<
    Record<Slot['key'], UploadFile[] | undefined>
  >(isNew ? { assignment: [], submissions: [], roster: [] } : {
    assignment: undefined,
    submissions: undefined,
    roster: undefined,
  })
  // 各槽位上传中标志（锁确认按钮语义：有任务在传则不许点门闩）
  const [uploading, setUploading] = useState<Record<Slot['key'], boolean>>({
    assignment: false,
    submissions: false,
    roster: false,
  })
  // 各槽位删除请求进行中（按钮 loading）
  const [deleting, setDeleting] = useState<Record<Slot['key'], boolean>>({
    assignment: false,
    submissions: false,
    roster: false,
  })
  const [confirming, setConfirming] = useState(false)

  // 上传页在「新建」流程里 replaceUrl 后，本组件仍是同一实例（路由段变化）；
  // 用 ref 记录初始加载，避免 effect 依赖 batchId 重复拉详情
  const initializedRef = useRef(false)

  // —— new 流程连续上传竞态修补（2026-11-18）——
  // batchIdRef：「new 流程已建立的批次号」权威值（state 异步延迟不影响读）。
  // 首传成功立即写 ref；门闩/后续上传都读它，不等 React state 提交。
  const batchIdRef = useRef<number | null>(isNew ? null : Number(id) || null)
  // uploadChainRef：本页所有上传的串行执行链（promise 链）。new 流程首传建批、
  // 后续上传带 ref 里的批次号——按派发顺序一个接一个跑（JS 单线程，同步
  // dispatch 顺序即排队顺序）。串行化同时消灭两个竞态：
  // 1. 毫秒级连拖多份 → 后端「无 batch_id 自动建批」拆散进多个批次（本卡根因）；
  // 2. 多份同时写同一批次行 → MySQL 死锁 1213（2026-11-18 浏览器实测抓到：
  //    排队者被共享 promise 同时唤醒并发 UPDATE batches）。
  // 链上前一步失败不影响后一步执行（then(fn, fn)），失败者不带批次号重走
  // 建批路径或正常报错透出。
  const uploadChainRef = useRef<Promise<unknown>>(Promise.resolve())

  const loadBatch = useCallback(
    async (bid: number) => {
      setLoading(true)
      setLoadError(null)
      try {
        const data = await get<BatchDetail>(`/api/batches/${bid}`)
        setBatchName(data.name)
        setBatchStatus(data.status)
        // 后端已有材料 → fileList 保持 undefined（槽位显示「已上传」+ 可删除）；
        // 没有材料 → 空数组（槽位可传）
        setFileLists({
          assignment: data.materials.assignment ? undefined : [],
          submissions: data.materials.submissions ? undefined : [],
          roster: data.materials.roster ? undefined : [],
        })
      } catch (err) {
        setLoadError(err instanceof Error ? err.message : '加载批次信息失败')
      } finally {
        setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    if (isNew || initializedRef.current) return
    initializedRef.current = true
    const bid = Number(id)
    if (Number.isFinite(bid)) {
      setBatchId(bid)
      void loadBatch(bid)
    }
  }, [id, isNew, loadBatch])

  /** 删除已上传材料（任务 C）：DELETE /api/uploads/{bid}/{kind} → loadBatch 刷新槽位 */
  const handleDeleteMaterial = useCallback(
    async (slot: Slot) => {
      if (!batchId) return
      setDeleting((prev) => ({ ...prev, [slot.key]: true }))
      try {
        await del<DeleteMaterialResult>(`/api/uploads/${batchId}/${slot.key}`)
        message.success(`${slot.label}已删除，可重新上传`)
        await loadBatch(batchId)
      } catch (err) {
        message.error(err instanceof Error ? err.message : `${slot.label}删除失败`)
      } finally {
        setDeleting((prev) => ({ ...prev, [slot.key]: false }))
      }
    },
    [batchId, loadBatch, message],
  )

  // 三材料是否齐备：每个槽位「已有（undefined）或本地有已完成的文件」
  // （2026-11-18 收紧：status=done 才算数——受控回显现在保留 uploading 条目，
  // 若只看 length>0，上传中的文件会让门闩提前亮起，onError 后更会误判齐备）
  const allReady = useMemo(
    () =>
      SLOTS.every((s) => {
        const fl = fileLists[s.key]
        return fl === undefined || fl.some((f) => f.status === 'done')
      }),
    [fileLists],
  )
  const anyUploading = Object.values(uploading).some(Boolean)
  const anyDeleting = Object.values(deleting).some(Boolean)
  // 缺哪些材料（按钮 disabled 提示文案，FR-04「提示缺哪项」；与 allReady 同口径
  // —— uploading/error 条目不算已有，仍计「缺」）
  const missingLabels = SLOTS.filter((s) => {
    const fl = fileLists[s.key]
    return fl !== undefined && !fl.some((f) => f.status === 'done')
  }).map((s) => s.label)

  const doUpload = useCallback(
    async (slot: Slot, file: File) => {
      // new 流程：batchIdRef 有值（批次已建立）→ 直接带批次号；无值 → 本次
      // 上传即「建批请求」，不带 batch_id 让后端自动建批。上传全部经
      // customRequest 的串行链排队执行，前后有序，绝无并发散批。
      const targetBatchId = isNew
        ? (batchIdRef.current ?? undefined)
        : (batchId ?? undefined)
      try {
        const data = await upload<UploadResult>(slot.endpoint, file, targetBatchId)
        // new 流程首传成功：把真实 batch_id 写进 ref（权威值）。不 replaceState
        // 换地址——方案 A1，地址栏保持 /batches/new/upload 直到门闩 navigate
        // 进契约页（那次重挂载无害），避免路由 key 变化掐断在途上传。
        if (isNew && batchIdRef.current === null && data.batch_id) {
          batchIdRef.current = data.batch_id
          setBatchId(data.batch_id)
          setBatchName(`未命名批次-${slot.label}`)
        }
        if (slot.key === 'roster' && data.roster_id) {
          message.success(`花名册已上传（名单 ID ${data.roster_id}）`)
        } else {
          message.success(`${slot.label}已上传`)
        }
      } catch (err) {
        // 415 格式 / 413 大小 / 404 批次不存在 → 统一中文透出
        message.error(err instanceof Error ? err.message : `${slot.label}上传失败`)
        throw err
      }
    },
    [batchId, isNew, message],
  )

  const renderSlot = (slot: Slot) => {
    const fl = fileLists[slot.key]
    const alreadyBound = fl === undefined // 后端已有该材料
    const fileList: UploadFile[] = fl ?? []
    // 批改中禁改材料（删除按钮禁用 + 提示）
    const batchRunning = batchStatus === 'running'

    return (
      <ProCard
        key={slot.key}
        title={slot.label}
        extra={
          alreadyBound ? (
            <>
              <Typography.Text type="success">
                <CheckCircleFilled /> 已上传（可删除后重传）
              </Typography.Text>
              {batchRunning ? (
                <Tooltip title="批改中不可修改材料">
                  <Button size="small" danger disabled style={{ marginLeft: 8 }}>
                    删除
                  </Button>
                </Tooltip>
              ) : (
                <Popconfirm
                  title="删除后需重新上传，确认？"
                  okText="删除"
                  cancelText="取消"
                  onConfirm={() => void handleDeleteMaterial(slot)}
                >
                  <Button
                    size="small"
                    danger
                    disabled={!batchId}
                    loading={deleting[slot.key]}
                    style={{ marginLeft: 8 }}
                  >
                    删除
                  </Button>
                </Popconfirm>
              )}
            </>
          ) : null
        }
        headerBordered
        style={{ minHeight: 260 }}
      >
        <Upload.Dragger
          accept={slot.accept}
          maxCount={1}
          // 已有材料的槽位整体禁用（fileList 受控回显口径；删除后经 loadBatch 放开）
          disabled={alreadyBound}
          fileList={fileList}
          onRemove={() => {
            // 仅清本地待传文件；后端已落库材料用 extra 区「删除」按钮走后端端点
            setFileLists((prev) => ({ ...prev, [slot.key]: [] }))
          }}
          beforeUpload={(file) => {
            // 前端先拦：扩展名 + 大小（后端 415/413 兜底）
            const name = file.name.toLowerCase()
            const extOk = slot.exts.some((ext) => name.endsWith(ext))
            if (!extOk) {
              message.error(`「${slot.label}」仅支持 ${slot.hint}`)
              return Upload.LIST_IGNORE
            }
            if (file.size > slot.maxSizeMB * 1024 * 1024) {
              message.error(`文件超过 ${slot.maxSizeMB}MB 上限`)
              return Upload.LIST_IGNORE
            }
            return true
          }}
          customRequest={async ({ file, onSuccess, onError }) => {
            // 串行链排队（2026-11-18 竞态修补核心）：把本次上传挂到
            // uploadChainRef 链尾，等链上前面所有上传完成（成功或失败）才轮
            // 到自己。无论用户以什么节奏拖文件（毫秒级连发也算），new 流程
            // 首传建批写入 batchIdRef 后，后续上传必然拿到同一批次号；同时
            // 后端不再并发 UPDATE 同一批次行（消灭 MySQL 死锁 1213）。
            const run = async () => {
              await doUpload(slot, file as File)
            }
            // then(fn, fn)：前一步失败也继续跑自己，不吞错误（错误在 doUpload
            // 内已 message 透出，这里 catch 保持链不断）
            uploadChainRef.current = uploadChainRef.current.then(run, run)
            setUploading((prev) => ({ ...prev, [slot.key]: true }))
            try {
              await uploadChainRef.current
              onSuccess?.({})
            } catch (err) {
              onError?.(err instanceof Error ? err : new Error('上传失败'))
            } finally {
              setUploading((prev) => ({ ...prev, [slot.key]: false }))
            }
          }}
          onChange={({ fileList: nfl }: UploadChangeParam<UploadFile>) => {
            // 受控回显：原样同步（2026-11-18 修补——此前过滤 status=uploading
            // 会把 AntD 拖入即建的「上传中」条目受控清空，onSuccess 后条目已
            // 不存在，槽位永远空白=用户「拖了没反应」的根因）。保留全状态：
            // 上传中显示文件名，done 后齐备判定生效（allReady 看 length>0）。
            // removed 状态条目仍需剔除（本地移除动作）。
            const visibleList = nfl.filter((f: UploadFile) => f.status !== 'removed')
            setFileLists((prev) => ({ ...prev, [slot.key]: visibleList }))
          }}
        >
          <p className="ant-upload-drag-icon">
            <CloudUploadOutlined />
          </p>
          <p className="ant-upload-text">点击或拖拽上传{slot.label}</p>
          <p className="ant-upload-hint">{slot.hint}，最大 200MB</p>
        </Upload.Dragger>
      </ProCard>
    )
  }

  // —— 三态：加载 / 错误 / 正常 ——
  if (loading) {
    return (
      <PageContainer header={{ title: '上传材料' }}>
        <Spin tip="正在加载批次信息…" style={{ display: 'block', margin: '80px auto' }} />
      </PageContainer>
    )
  }
  if (loadError) {
    return (
      <PageContainer header={{ title: '上传材料' }}>
        <StepBar batchId={isNew ? 'new' : id} current="upload" status={batchStatus} />
        <Typography.Paragraph type="danger">{loadError}</Typography.Paragraph>
        <Button onClick={() => batchId && void loadBatch(batchId)}>重试</Button>
      </PageContainer>
    )
  }

  return (
    <PageContainer
      header={{
        title: batchName || (isNew ? '新建批次' : `批次 #${id}`),
        subTitle: '上传三项材料后进入契约配置',
      }}
    >
      <StepBar batchId={isNew ? 'new' : (batchId ?? id)} current="upload" status={batchStatus} />
      <ProCard gutter={16} style={{ background: 'transparent' }}>
        {SLOTS.map(renderSlot)}
      </ProCard>

      {/* 门闩：三材料齐备才亮；有上传/删除任务在途时也锁住（防半套材料进契约） */}
      <div style={{ marginTop: 24, textAlign: 'center' }}>
        <Button
          type="primary"
          size="large"
          disabled={!allReady || anyUploading || anyDeleting}
          loading={confirming}
          onClick={async () => {
            // 门闩读 ref（2026-11-18 修补）：batchIdRef 是「已建立批次号」的
            // 权威值——首传成功即写入，不等 React state 异步提交；排队中的
            // 共享 promise 已在上传按钮层拦住（anyUploading 锁门闩），走到
            // 这里必然所有上传都已落批次。null → 用户没传过材料。
            const establishedBatchId = batchIdRef.current ?? batchId
            if (!establishedBatchId) {
              message.warning('请先上传材料')
              return
            }
            setConfirming(true)
            try {
              // POST /api/batches 门闩：后端再校验一次三材料路径齐备（缺哪项报哪项）
              await post<CreateBatchResult>('/api/batches', {
                batch_id: establishedBatchId,
              })
              navigate(`/batches/${establishedBatchId}/contract`)
            } catch (err) {
              message.error(err instanceof Error ? err.message : '进入契约配置失败')
            } finally {
              setConfirming(false)
            }
          }}
        >
          {allReady ? '完成上传，配置契约' : `还缺：${missingLabels.join('、')}`}
        </Button>
      </div>
    </PageContainer>
  )
}
