/**
 * 页 1 上传页（frontend-design.md §4）：
 * PageContainer + ProCard 三栏 + 3×Upload.Dragger（accept/beforeUpload 校验按 §4；
 * customRequest 走 client；fileList 受控回显——刷新后从 GET /api/batches/{id} 的
 * materials 回显已有材料）+ Steps 共享组件（当前=第 1 段）+ 底部按钮（三材料齐备才亮）
 * → POST /api/batches（门闩）→ 跳契约页。
 *
 * 「新建批次」入口（/batches/new/upload）：
 * id=new 时第一份材料上传不带 batch_id，后端自动建批次（POST /api/uploads/* 可选
 * batch_id 语义）；成功后用响应 batch_id replaceUrl 成真实地址，后续上传带 batch_id。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CheckCircleFilled, CloudUploadOutlined } from '@ant-design/icons'
import {
  App as AntdApp,
  Button,
  Spin,
  Typography,
  Upload,
} from 'antd'
import type { UploadChangeParam, UploadFile } from 'antd/es/upload'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { useNavigate, useParams } from 'react-router-dom'
import StepBar from '../components/StepBar'
import { get, post, upload } from '../api/client'
import type { BatchDetail, CreateBatchResult, UploadResult } from '../api/types'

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
  const [loading, setLoading] = useState(!isNew)
  const [loadError, setLoadError] = useState<string | null>(null)

  // 三材料槽位的受控 fileList：undefined=后端已有材料（置灰不再传）
  const [fileLists, setFileLists] = useState<
    Record<Slot['key'], UploadFile[] | undefined>
  >({ assignment: undefined, submissions: undefined, roster: undefined })
  // 各槽位上传中标志（锁确认按钮语义：有任务在传则不许点门闩）
  const [uploading, setUploading] = useState<Record<Slot['key'], boolean>>({
    assignment: false,
    submissions: false,
    roster: false,
  })
  const [confirming, setConfirming] = useState(false)

  // 上传页在「新建」流程里 replaceUrl 后，本组件仍是同一实例（路由段变化）；
  // 用 ref 记录初始 id，避免 effect 依赖 batchId 重复拉详情
  const initializedRef = useRef(false)

  const loadBatch = useCallback(
    async (bid: number) => {
      setLoading(true)
      setLoadError(null)
      try {
        const data = await get<BatchDetail>(`/api/batches/${bid}`)
        setBatchName(data.name)
        // 后端已有材料 → fileList 保持 undefined（槽位显示「已上传」置灰）；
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

  // 三材料是否齐备：每个槽位「已有（undefined）或本地已选文件」
  const allReady = useMemo(
    () =>
      SLOTS.every((s) => {
        const fl = fileLists[s.key]
        return fl === undefined || fl.length > 0
      }),
    [fileLists],
  )
  const anyUploading = Object.values(uploading).some(Boolean)
  // 缺哪些材料（按钮 disabled 提示文案，FR-04「提示缺哪项」）
  const missingLabels = SLOTS.filter((s) => {
    const fl = fileLists[s.key]
    return fl !== undefined && fl.length === 0
  }).map((s) => s.label)

  const doUpload = useCallback(
    async (slot: Slot, file: File) => {
      const targetBatchId = isNew ? undefined : (batchId ?? undefined)
      try {
        const data = await upload<UploadResult>(slot.endpoint, file, targetBatchId)
        // 新建流程：首传拿到真实 batch_id，replaceUrl 把 /batches/new/upload
        // 换成 /batches/{id}/upload——此时组件实例复用，只更新内部 state
        if (isNew && data.batch_id && batchId === null) {
          setBatchId(data.batch_id)
          setBatchName(`未命名批次-${slot.label}`)
          window.history.replaceState(null, '', `/batches/${data.batch_id}/upload`)
        }
        if (slot.key === 'roster' && data.roster_id) {
          message.success(`花名册已上传（名单 ID ${data.roster_id}）`)
        } else {
          message.success(`${slot.label}已上传`)
        }
      } catch (err) {
        // 415 格式 / 413 大小 / 404 批次不存在 → 统一中文透出
        message.error(err instanceof Error ? err.message : `${slot.label}上传失败`)
      }
    },
    [batchId, isNew, message],
  )

  const renderSlot = (slot: Slot) => {
    const fl = fileLists[slot.key]
    const alreadyBound = fl === undefined // 后端已有该材料
    const fileList: UploadFile[] = fl ?? []

    return (
      <ProCard
        key={slot.key}
        title={slot.label}
        extra={
          alreadyBound ? (
            <Typography.Text type="success">
              <CheckCircleFilled /> 已上传（重新上传请先删除）
            </Typography.Text>
          ) : null
        }
        headerBordered
        style={{ minHeight: 260 }}
      >
        <Upload.Dragger
          accept={slot.accept}
          maxCount={1}
          // 已有材料的槽位整体禁用（fileList 受控回显口径）
          disabled={alreadyBound}
          fileList={fileList}
          onRemove={() => {
            // 仅清本地待传文件；后端已落库材料不在此处删除（删除批次才能清）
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
            setUploading((prev) => ({ ...prev, [slot.key]: true }))
            try {
              await doUpload(slot, file as File)
              onSuccess?.({})
            } catch (err) {
              onError?.(err instanceof Error ? err : new Error('上传失败'))
            } finally {
              setUploading((prev) => ({ ...prev, [slot.key]: false }))
            }
          }}
          onChange={({ fileList: nfl }: UploadChangeParam<UploadFile>) => {
            // 受控回显：成功/删除同步进 state（status=done 才算齐备）
            const doneList = nfl.filter(
              (f: UploadFile) => f.status === 'done' || f.status === undefined,
            )
            setFileLists((prev) => ({ ...prev, [slot.key]: doneList }))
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
        <StepBar batchId={isNew ? 'new' : id} current="upload" />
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
      <StepBar batchId={isNew ? 'new' : (batchId ?? id)} current="upload" />
      <ProCard gutter={16} style={{ background: 'transparent' }}>
        {SLOTS.map(renderSlot)}
      </ProCard>

      {/* 门闩：三材料齐备才亮；有上传任务在途时也锁住（防半套材料进契约） */}
      <div style={{ marginTop: 24, textAlign: 'center' }}>
        <Button
          type="primary"
          size="large"
          disabled={!allReady || anyUploading}
          loading={confirming}
          onClick={async () => {
            if (!batchId) {
              message.warning('请先上传材料')
              return
            }
            setConfirming(true)
            try {
              // POST /api/batches 门闩：后端再校验一次三材料路径齐备（缺哪项报哪项）
              await post<CreateBatchResult>('/api/batches', { batch_id: batchId })
              navigate(`/batches/${batchId}/contract`)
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
