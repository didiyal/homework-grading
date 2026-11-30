/**
 * 页 0 批次列表（frontend-design.md §4 P0）：
 * ProTable（search=false）——列：名称/状态 Tag/三材料勾选图标/students_count/创建时间/操作。
 * 数据 GET /api/batches（request 模式）；重命名 PATCH；删除 DELETE（Modal.confirm 二次确认）。
 *
 * 新建批次体验设计（注明）：
 * 「新建批次」直接导航到 /batches/new/upload（不带数字 id）。上传页看到 id=new 时，
 * 第一份材料上传走后端「不传 batch_id 自动建批次」语义（POST /api/uploads/* 的
 * 可选 batch_id），用响应里的 batch_id replaceUrl 成真实批次地址后继续上传其余材料。
 * 理由：后端没有「先建空批次」端点（POST /api/batches 是三材料齐备后的门闩确认），
 * 自动建批是后端既有语义，天然贴合。
 *
 * 状态列文案与色（§4）：pending 待上传 / running 批改中 / done 已完成 /
 * interrupted 已中断 / failed 批改失败。running 行禁删（后端 409 双保险）。
 */
import { useCallback, useRef, useState } from 'react'
import { CheckCircleFilled, CloseCircleFilled, PlusOutlined } from '@ant-design/icons'
import { App as AntdApp, Button, Input, Modal, Popconfirm, Space, Tag, Typography } from 'antd'
import { PageContainer, ProTable } from '@ant-design/pro-components'
import type { ActionType, ProColumns } from '@ant-design/pro-components'
import dayjs from 'dayjs'
import { useNavigate } from 'react-router-dom'
import { deleteBatch, getBatchList, renameBatch } from '../api/batches'
import { errText } from '../shared/errorMessage'
import type { Batch, BatchStatus } from '../api/types'

// 批次状态 → Tag 色/文案（前端展示口径；后端只回英文枚举）
const STATUS_META: Record<BatchStatus, { color: string; text: string }> = {
  pending: { color: 'default', text: '待上传' },
  running: { color: 'processing', text: '批改中' },
  done: { color: 'success', text: '已完成' },
  interrupted: { color: 'warning', text: '已中断' },
  failed: { color: 'error', text: '批改失败' },
}

function StatusTag({ status }: { status: Batch['status'] }) {
  if (!status) return <Tag>未知</Tag>
  const meta = STATUS_META[status] ?? { color: 'default', text: status }
  return <Tag color={meta.color}>{meta.text}</Tag>
}

/**
 * 批次名点击的落地页：按批次当前阶段智能跳转，不再一律回上传页。
 * - running/interrupted → 进度页（看实时批改/中断原因）
 * - done/failed         → 结果页（看分数与失败行）
 * - pending             → 材料齐则契约页（雨课堂导入/已上传完），否则上传页
 */
function batchLandingPath(batch: Batch): string {
  const base = `/batches/${batch.batch_id}`
  switch (batch.status) {
    case 'running':
    case 'interrupted':
      return `${base}/progress`
    case 'done':
    case 'failed':
      return `${base}/results`
    case 'pending': {
      const ready =
        batch.materials?.assignment && batch.materials?.submissions && batch.materials?.roster
      return ready ? `${base}/contract` : `${base}/upload`
    }
    default:
      return `${base}/upload`
  }
}

/** 三材料勾选图标：齐=绿勾，缺=灰叉（tooltip 说明） */
function MaterialIcons({ batch }: { batch: Batch }) {
  const items: { key: keyof Batch['materials']; label: string }[] = [
    { key: 'assignment', label: '作业要求' },
    { key: 'submissions', label: '提交包' },
    { key: 'roster', label: '花名册' },
  ]
  return (
    <Space size={4}>
      {items.map(({ key, label }) => {
        const ok = batch.materials[key]
        return (
          <Typography.Text
            key={key}
            title={`${label}：${ok ? '已上传' : '未上传'}`}
            style={{ cursor: 'default' }}
          >
            {ok ? (
              <CheckCircleFilled style={{ color: '#52c41a' }} />
            ) : (
              <CloseCircleFilled style={{ color: '#d9d9d9' }} />
            )}
          </Typography.Text>
        )
      })}
    </Space>
  )
}

export default function BatchListPage() {
  const navigate = useNavigate()
  const { message } = AntdApp.useApp()
  const actionRef = useRef<ActionType | undefined>(undefined)
  // 重命名弹窗当前批次（null=关闭）
  const [renaming, setRenaming] = useState<Batch | null>(null)
  const [renameValue, setRenameValue] = useState('')

  /**
   * 重命名提交（A6 去重）：Modal onOk 与 Input onPressEnter 原为逐字重复的两段
   * （trim → 非空校验 → PATCH → success → reload → catch），收敛为一处。
   */
  const doRename = useCallback(async () => {
    if (!renaming) return
    const name = renameValue.trim()
    if (!name) {
      message.warning('批次名不能为空')
      return
    }
    try {
      await renameBatch(renaming.batch_id, name)
      message.success('已重命名')
      setRenaming(null)
      actionRef.current?.reload()
    } catch (err) {
      // 后端 400 invalid_batch_name 的中文 message 直接透出
      message.error(errText(err, '重命名失败'))
    }
  }, [message, renaming, renameValue])

  const columns: ProColumns<Batch>[] = [
    {
      title: '名称',
      dataIndex: 'name',
      render: (_, record) => (
        <a onClick={() => navigate(batchLandingPath(record))}>{record.name}</a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 96,
      render: (_, record) => <StatusTag status={record.status} />,
    },
    {
      title: '材料',
      dataIndex: 'materials',
      width: 110,
      render: (_, record) => <MaterialIcons batch={record} />,
    },
    {
      title: '学生数',
      dataIndex: 'students_count',
      width: 88,
      align: 'right',
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 170,
      render: (_, record) =>
        record.created_at ? dayjs(record.created_at).format('YYYY-MM-DD HH:mm') : '-',
    },
    {
      title: '操作',
      valueType: 'option',
      width: 160,
      render: (_, record) => [
        <a
          key="rename"
          onClick={() => {
            setRenaming(record)
            setRenameValue(record.name)
          }}
        >
          重命名
        </a>,
        // running 行禁删（前端拦 + 后端 409 双保险）
        record.status === 'running' ? (
          <Typography.Text key="delete" type="secondary">
            删除
          </Typography.Text>
        ) : (
          <Popconfirm
            key="delete"
            title="确认删除该批次？"
            description="批次及其全部材料、成绩数据将被清除，不可恢复。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={async () => {
              try {
                await deleteBatch(record.batch_id)
                message.success('批次已删除')
                actionRef.current?.reload()
              } catch (err) {
                message.error(errText(err, '删除失败'))
              }
            }}
          >
            <a style={{ color: '#ff4d4f' }}>删除</a>
          </Popconfirm>
        ),
      ],
    },
  ]

  return (
    <PageContainer
      header={{ title: '批次列表', extra: [
        <Button
          key="new"
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => navigate('/batches/new/upload')}
        >
          新建批次
        </Button>,
      ] }}
    >
      <ProTable<Batch>
        rowKey="batch_id"
        actionRef={actionRef}
        columns={columns}
        search={false}
        options={{ density: true, setting: true, reload: true }}
        request={async () => {
          try {
            const data = await getBatchList()
            return { data, success: true }
          } catch (err) {
            message.error(errText(err, '加载批次列表失败'))
            return { data: [], success: false }
          }
        }}
        pagination={{ pageSize: 10 }}
        // 空态引导：没有批次时引导去新建（三态之空态）
        locale={{ emptyText: '暂无批次，点击右上角「新建批次」开始' }}
      />

      <Modal
        title="重命名批次"
        open={renaming !== null}
        okText="保存"
        cancelText="取消"
        onCancel={() => setRenaming(null)}
        onOk={doRename}
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
          批次名 1~128 个字符
        </Typography.Paragraph>
        <Input
          value={renameValue}
          onChange={(e) => setRenameValue(e.target.value)}
          placeholder="请输入批次名"
          maxLength={128}
          showCount
          onPressEnter={() => void doRename()}
        />
      </Modal>
    </PageContainer>
  )
}
