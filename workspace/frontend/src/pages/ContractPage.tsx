/**
 * 页 2 契约配置页（frontend-design.md §4）：
 * StepsForm 三步：
 *   ① 表单：assignment_type Radio（报告类/编程类）、severity Radio（宽松/适中/严格）、
 *      base_score ProFormDigit 0-100、topic_keywords Select mode="tags"、extra_requirements TextArea
 *   ② 合并契约预览 + 确认门：元信息一行 + 评分维度表格（权重/评分要点/本次调整）
 *      + 权重合计校验 + 折叠完整契约文本；无 dimensions 时回退原 Descriptions 样式；
 *      底部确认门：ProFormCheckbox「我已核对全部条款」validator 不勾不提交
 *      + 总 onFinish 叠 Modal.confirm（2026-11-23 用户定：勾选并入第 2 步底部，
 *      不再单独占一步，三步流程并为两步）
 *
 * 红线：PUT /api/contracts/{id} 是同步 LLM 调用 ~10s——按钮 loading +
 * 文案「正在生成合并契约…」，严禁重复提交（submitter render 里 loading=merging 锁）。
 * GET 回显已存契约；confirmed_by_teacher=true 显示已确认态。
 * 编程类提示（FR-10）：仓库核查固定不联网模式，界面明确说明。
 *
 * StepsForm 机制说明（2026-11-18 读 pro-form 源码 + 运行时异常栈实证）：
 * - children 每步**必须**是 <StepsForm.StepForm>（pro-form 在 StepsFormWarp.StepForm
 *   静态属性导出）：只有它内部渲染 BaseForm、把 formRef 注册进 formArrayRef、
 *   消费 StepFormProvide。此前自定义 Step1Form（div 透传壳）不是 BaseForm：
 *   submit() 时 formArrayRef.current[0] 为 undefined → TypeError 被 submitter
 *   onClick 的 void 吞掉 → 「点击没反应、PUT 不发」（用户实测 bug 根因）；
 * - 每步元素 props（含 onFinish）经 StepFormProvide 注入 StepForm，校验通过
 *   → onFinish 返回 true → next() 进下一步；
 * - 最后一步不传 per-step onFinish → 总 onFinish 接收全表单值（含 ack，
 *   ack 现寄宿在第 2 步/末步表单里）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  App as AntdApp,
  Alert,
  Button,
  Collapse,
  Descriptions,
  Result,
  Space,
  Table,
  Tag,
  Typography,
} from 'antd'
import { FileTextOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import {
  PageContainer,
  ProFormCheckbox,
  ProFormDigit,
  ProFormRadio,
  ProFormSelect,
  ProFormTextArea,
  StepsForm,
} from '@ant-design/pro-components'
import { useNavigate, useParams } from 'react-router-dom'
import StepBar from '../components/StepBar'
import PageState from '../components/PageState'
import { confirmContract, getContract, putContract } from '../api/contracts'
import { getBatch } from '../api/batches'
import { useBatchStatus } from '../hooks/useBatchStatus'
import { errText } from '../shared/errorMessage'
import type { BatchDetail, Contract, DimensionOverride, DimensionSpec } from '../api/types'

/** 契约表单值（三步合并后的总表单值） */
interface ContractFormValues {
  assignment_type: '报告类' | '编程类'
  severity: '宽松' | '适中' | '严格'
  base_score: number
  topic_keywords: string[]
  extra_requirements: string
  ack?: boolean
}

/** dimension_overrides → Tag 色/文案（增权/降权/新增/移除，LLM 输出字段兜底） */
function overrideTag(ov: DimensionOverride) {
  const action = typeof ov.action === 'string' ? ov.action : ''
  const delta =
    ov.delta !== undefined && (typeof ov.delta === 'number' || typeof ov.delta === 'string')
      ? ` ${ov.delta}`
      : ''
  if (action === 'increase') return { color: 'orange', text: `增权${delta}` }
  if (action === 'decrease') return { color: 'gold', text: `降权${delta}` }
  if (action === 'add') return { color: 'green', text: '新增维度' }
  if (action === 'remove') return { color: 'red', text: '移除维度' }
  return { color: 'blue', text: action || '调整' }
}

/** 第 2 步评分维度表列定义（「本次调整」列按维度名匹配 dimension_overrides） */
function dimensionColumns(
  overrides: DimensionOverride[],
): ColumnsType<DimensionSpec> {
  return [
    { title: '维度', dataIndex: 'name', width: 150 },
    {
      title: '权重',
      dataIndex: 'weight',
      width: 100,
      render: (_, record) => `${record.weight}%`,
    },
    {
      title: '评分要点',
      dataIndex: 'criteria',
      render: (_, record) =>
        typeof record.criteria === 'string' && record.criteria.trim()
          ? record.criteria
          : '—',
    },
    {
      title: '本次调整',
      key: 'change',
      width: 130,
      render: (_, record) => {
        const ov = overrides.find((item) => item.dimension === record.name)
        if (!ov) return <Typography.Text type="secondary">维持</Typography.Text>
        const meta = overrideTag(ov)
        return <Tag color={meta.color}>{meta.text}</Tag>
      },
    },
  ]
}

/**
 * （2026-11-18 已废弃）原自定义 Step1Form div 透传壳——StepsForm 的 children
 * 必须是 StepsForm.StepForm（见文件头机制说明），div 壳无 BaseForm 实例导致
 * submit 链 TypeError 被吞。三步均已改用 StepsForm.StepForm。
 */

export default function ContractPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { message, modal } = AntdApp.useApp()

  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  // GET 回显的契约（表单初值 + 已保存提示）
  const [contract, setContract] = useState<Contract | null>(null)
  // 批次来源与雨课堂 ID：「打开试卷」据此分流到雨课堂原卷或本地 DOCX 文本页
  const [batch, setBatch] = useState<BatchDetail | null>(null)
  // PUT 返回的合并结果（第 2/3 步预览数据源）
  const [merged, setMerged] = useState<Contract | null>(null)
  // PUT ~10s LLM 调用进行中（严禁重复提交）
  const [merging, setMerging] = useState(false)
  // 已确认终态（POST confirm 成功后显示 Result）
  const [confirmed, setConfirmed] = useState(false)
  // StepsForm 受控当前步（联动 submitter render）
  const [current, setCurrent] = useState(0)
  // stepsRef 不需要：submitter.render 已给 step

  // 批次状态（StepBar done 全步可点判定用；拉取失败不影响主流程）
  const { status: batchStatus } = useBatchStatus(id)

  /** 并行拉契约与批次概览；失败进 loadError（error 态「重试」复调本函数） */
  const loadContract = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const [data, batchData] = await Promise.all([getContract(id), getBatch(id)])
      setContract(data)
      setBatch(batchData)
      if (data.confirmed_by_teacher) setConfirmed(true)
    } catch (err) {
      setLoadError(errText(err, '加载契约失败'))
    } finally {
      setLoading(false)
    }
  }, [id])

  useEffect(() => {
    void loadContract()
  }, [loadContract])

  /** 雨课堂批次看原试卷（含图）；手动批次或缺雨课堂 ID 时看本地 assignment.docx 文本。 */
  const openPaper = () => {
    if (!batch) {
      message.warning('批次信息尚未加载，请稍后重试')
      return
    }
    const classroomId = batch.yuketang_classroom_id
    const examId = batch.yuketang_exam_id
    if (batch.source === 'yuketang' && classroomId !== null && examId !== null) {
      navigate(`/yuketang/classroom/${classroomId}/exam/${examId}/paper`, {
        state: { examTitle: batch.name },
      })
      return
    }
    navigate(`/batches/${batch.batch_id}/paper`)
  }

  if (loading) {
    return <PageState title="契约配置" state="loading" spinnerTip="正在加载契约…" />
  }
  if (loadError) {
    return (
      <PageState
        title="契约配置"
        state="error"
        error={loadError}
        onRetry={() => void loadContract()}
      >
        <StepBar batchId={id} current="contract" status={batchStatus} />
      </PageState>
    )
  }

  // 已确认态：显式 Result；「重新配置」重走 PUT → 后端自动重置确认门
  if (confirmed && !merged) {
    return (
      <PageState title="契约配置" state="content">
        <StepBar batchId={id} current="contract" status={batchStatus} />
        <Result
          status="success"
          title="契约已确认"
          subTitle="评分契约已锁定，可以发起批改；重新配置契约将要求再次确认。"
          extra={[
            <Button
              key="go"
              type="primary"
              onClick={() => navigate(`/batches/${id}/progress`)}
            >
              去发起批改
            </Button>,
            <Button key="edit" onClick={() => setConfirmed(false)}>
              重新配置契约
            </Button>,
            <Button key="paper" icon={<FileTextOutlined />} onClick={openPaper}>
              打开试卷
            </Button>,
          ]}
        />
      </PageState>
    )
  }

  /** 第 1 步提交：表单校验通过后 PUT 合并契约（~10s LLM，loading 锁防重复提交） */
  const runMerge = async (values: Partial<ContractFormValues>): Promise<boolean> => {
    setMerging(true)
    try {
      const data = await putContract(id, {
        assignment_type: values.assignment_type ?? '报告类',
        severity: values.severity ?? '宽松',
        base_score: values.base_score ?? 60,
        topic_keywords: values.topic_keywords ?? [],
        extra_requirements: values.extra_requirements ?? '',
      })
      setMerged(data)
      message.success('合并契约已生成，请核对')
      return true
    } catch (err) {
      message.error(errText(err, '合并契约生成失败'))
      return false
    } finally {
      setMerging(false)
    }
  }

  // 合并结果容错：旧数据可能缺 dimensions / dimension_overrides（响应字段缺省）
  const mergedDims: DimensionSpec[] =
    merged && Array.isArray(merged.dimensions) ? merged.dimensions : []
  const mergedOverrides: DimensionOverride[] =
    merged && Array.isArray(merged.dimension_overrides)
      ? merged.dimension_overrides
      : []
  const totalWeight =
    Math.round(
      mergedDims.reduce(
        (sum, dim) =>
          sum +
          (typeof dim.weight === 'number' && Number.isFinite(dim.weight) ? dim.weight : 0),
        0,
      ) * 10,
    ) / 10

  return (
    <PageContainer
      header={{
        title: '契约配置',
        extra: (
          <Button icon={<FileTextOutlined />} onClick={openPaper}>
            打开试卷
          </Button>
        ),
      }}
    >
      <StepBar batchId={id} current="contract" status={batchStatus} />

      {contract?.merged_policy && !merged ? (
        <Alert
          style={{ marginBottom: 16 }}
          type="info"
          showIcon
          message="检测到已保存的契约；重新生成将重新合并，并要求重新确认。"
        />
      ) : null}

      <StepsForm<ContractFormValues>
        current={current}
        onCurrentChange={setCurrent}
        // 总提交（最后一步「提交」触发）：先叠 Modal.confirm 二次确认，再 POST confirm
        onFinish={async () => {
          if (!merged) {
            message.warning('请先生成合并契约')
            return false
          }
          const ok = await new Promise<boolean>((resolve) => {
            modal.confirm({
              title: '确认契约并锁定？',
              content: '确认后契约生效，即可发起批改；如需修改请重新生成契约。',
              okText: '确认契约',
              cancelText: '再想想',
              onOk: () => resolve(true),
              onCancel: () => resolve(false),
            })
          })
          if (!ok) return false
          try {
            await confirmContract(id)
            message.success('契约已确认，请发起批改')
            // 2026-11-23 用户定：确认后直接进批改发起页，不停留在契约页结果态
            navigate(`/batches/${id}/progress`)
            return true
          } catch (err) {
            message.error(errText(err, '确认失败'))
            return false
          }
        }}
        submitter={{
          render: (props, dom) => {
            // 第 1 步：下一步按钮 = 「生成合并契约」，loading=merging（严禁重复提交）
            if (props.step === 0) {
              return [
                <Button
                  key="merge"
                  type="primary"
                  loading={merging}
                  disabled={merging}
                  onClick={() => {
                    // submitter.render 的 props.onSubmit 类型含 undefined（form 未就绪时），
                    // StepsForm 内部 onSubmit 必然就绪（按钮在其控制下渲染），此处断言安全
                    void props.onSubmit?.()
                  }}
                >
                  {merging ? '正在生成合并契约…' : '下一步：生成合并契约'}
                </Button>,
              ]
            }
            // 第 2 步（末步）：默认 上一步/提交（LLM 调用期正常不会停留在此）
            return dom
          },
        }}
      >
        {/* —— 第 1 步：表单（StepsForm.StepForm = BaseForm 宿主，见文件头说明） —— */}
        <StepsForm.StepForm
          onFinish={(values) => runMerge(values as Partial<ContractFormValues>)}
          style={{ maxWidth: 640 }}
        >
          <ProFormRadio.Group
            name="assignment_type"
            label="作业性质"
            rules={[{ required: true, message: '请选择作业性质' }]}
            initialValue={contract?.assignment_type ?? '报告类'}
            options={[
              { label: '报告类', value: '报告类' },
              { label: '编程类', value: '编程类' },
            ]}
            extra="选择「编程类」时，仓库核查固定为不联网模式：报告中仓库链接存在即计为有代码佐证；无任何仓库链接的提交不追加「可运行/功能」类加分。"
          />
          <ProFormRadio.Group
            name="severity"
            label="严厉度"
            rules={[{ required: true, message: '请选择严厉度' }]}
            initialValue={contract?.severity ?? '宽松'}
            options={[
              { label: '宽松', value: '宽松' },
              { label: '适中', value: '适中' },
              { label: '严格', value: '严格' },
            ]}
          />
          <ProFormDigit
            name="base_score"
            label="基础分"
            min={0}
            max={100}
            fieldProps={{ precision: 0 }}
            initialValue={contract?.base_score ?? 60}
            rules={[{ required: true, message: '请填写 0-100 的基础分' }]}
            extra="0–100；无任何加分时成绩即为基础分并标注「仅基础分」"
          />
          <ProFormSelect
            name="topic_keywords"
            label="特征词"
            mode="tags"
            placeholder="输入后回车添加"
            initialValue={contract?.topic_keywords ?? []}
            options={(contract?.topic_keywords ?? []).map((kw) => ({ label: kw, value: kw }))}
            fieldProps={{ tokenSeparators: [',', '，'] }}
            extra="候选词默认从作业要求文件自动提取，可增删"
          />
          <ProFormTextArea
            name="extra_requirements"
            label="其他要求"
            placeholder="组队、侧重、格式偏好等（选填）"
            initialValue={contract?.extra_requirements ?? ''}
            fieldProps={{ rows: 4 }}
          />
        </StepsForm.StepForm>

        {/* —— 第 2 步：合并契约预览（merged 来自第 1 步 PUT 响应）——
            同样必须是 StepsForm.StepForm（formArrayRef[1] 注册依赖它）—— */}
        <StepsForm.StepForm style={{ maxWidth: 760 }}>
          <Alert
            type="info"
            showIcon
            message="AI 已合并师生要求：以下为本次批改的最终评分契约（含每个维度的口径变化），请逐项核对。"
            style={{ marginBottom: 16 }}
          />
          {merged ? (
            <>
              {/* 元信息压成一行（小字说明 + Tag），下面一句人话解释口径 */}
              <Space size={[4, 8]} wrap style={{ marginBottom: 8 }}>
                <Typography.Text type="secondary">作业性质：</Typography.Text>
                <Tag>{merged.assignment_type}</Tag>
                <Typography.Text type="secondary">严厉度：</Typography.Text>
                <Tag>{merged.severity}</Tag>
                <Typography.Text type="secondary">基础分：</Typography.Text>
                <Tag>{merged.base_score}</Tag>
                <Typography.Text type="secondary">特征词：</Typography.Text>
                <Tag>
                  {merged.topic_keywords.length > 0
                    ? merged.topic_keywords.join('、')
                    : '无'}
                </Tag>
                <Typography.Text type="secondary">其他要求：</Typography.Text>
                <Tag>{merged.extra_requirements || '无'}</Tag>
              </Space>
              <Typography.Paragraph
                type="secondary"
                style={{ fontSize: 12, marginBottom: 12 }}
              >
                严厉度：宽松=有证据即给分，适中=按证据给满，严格=按规范度扣分；基础分=出现仅图片/内容极少/内容不相关/格式未解析时只给该分并封顶。
              </Typography.Paragraph>

              {mergedDims.length > 0 ? (
                <>
                  {/* 评分维度表（主体）：「本次调整」列按维度名匹配 dimension_overrides */}
                  <Table<DimensionSpec>
                    size="small"
                    bordered
                    pagination={false}
                    rowKey="name"
                    columns={dimensionColumns(mergedOverrides)}
                    dataSource={mergedDims}
                  />
                  <Typography.Text
                    style={{
                      display: 'block',
                      margin: '8px 0 16px',
                      ...(totalWeight === 100 ? {} : { color: '#fa8c16' }),
                    }}
                  >
                    权重合计 {totalWeight}%
                    {totalWeight === 100 ? '' : '（非 100%，请核对）'}
                  </Typography.Text>

                  {/* 完整契约文本折叠（ghost，默认收起） */}
                  <Collapse
                    ghost
                    items={[
                      {
                        key: 'policy',
                        label: '查看完整契约文本（评分时发给模型的实际文本）',
                        children: (
                          <Typography.Paragraph
                            style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}
                          >
                            {merged.merged_policy}
                          </Typography.Paragraph>
                        ),
                      },
                    ]}
                  />
                </>
              ) : (
                <>
                  {/* 回退分支：旧数据/后端未配置 dimensions → 原样展示 */}
                  <Descriptions
                    bordered
                    column={1}
                    items={[
                      { key: 'type', label: '作业性质', children: merged.assignment_type },
                      { key: 'sev', label: '严厉度', children: merged.severity },
                      { key: 'base', label: '基础分', children: String(merged.base_score) },
                      {
                        key: 'kw',
                        label: '特征词',
                        children:
                          merged.topic_keywords.length > 0
                            ? merged.topic_keywords.join('、')
                            : '（无）',
                      },
                      {
                        key: 'extra',
                        label: '其他要求',
                        children: merged.extra_requirements || '（无）',
                      },
                    ]}
                  />
                  <Typography.Paragraph
                    style={{ whiteSpace: 'pre-wrap', margin: '16px 0' }}
                  >
                    {merged.merged_policy}
                  </Typography.Paragraph>
                  {mergedOverrides.length > 0 ? (
                    <Space size={[8, 8]} wrap>
                      {mergedOverrides.map((ov, i) => {
                        const meta = overrideTag(ov)
                        const dim =
                          typeof ov.dimension === 'string' ? ov.dimension : `维度${i + 1}`
                        const reason =
                          typeof ov.reason === 'string' ? `（${ov.reason}）` : ''
                        return (
                          <Tag key={`${dim}-${i}`} color={meta.color}>
                            {dim}：{meta.text}
                            {reason}
                          </Tag>
                        )
                      })}
                    </Space>
                  ) : (
                    <Typography.Text type="secondary">（无维度调整）</Typography.Text>
                  )}
                </>
              )}
            </>
          ) : (
            <Typography.Text type="secondary">
              尚未生成合并契约，请回到上一步点击「生成合并契约」。
            </Typography.Text>
          )}

          {/* —— 确认门并入第 2 步底部（2026-11-23 用户定，原第 3 步撤销）——
              未生成契约时不渲染勾选（总 onFinish 仍拦「请先生成合并契约」）—— */}
          {merged ? (
            <>
              <Alert
                type="warning"
                showIcon
                message="确认后契约即锁定生效；如需调整请回上一步重新生成。"
                style={{ marginBottom: 16, marginTop: 8 }}
              />
              <ProFormCheckbox
                name="ack"
                rules={[
                  {
                    validator: (_, value) =>
                      value
                        ? Promise.resolve()
                        : Promise.reject(new Error('请勾选「我已核对全部条款」后才能确认')),
                  },
                ]}
              >
                我已核对全部条款
              </ProFormCheckbox>
            </>
          ) : null}
        </StepsForm.StepForm>
      </StepsForm>
    </PageContainer>
  )
}
