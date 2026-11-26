/**
 * 手动批次作业要求预览页（P-041）：
 * GET /api/batches/{id}/assignment-content → 非空 DOCX 段落逐段白卡展示。
 * 无材料时直接透出后端「该批次无作业要求材料」，截断时明确提示内容未完整显示。
 */
import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Empty, Skeleton, Typography, theme } from 'antd'
import { ArrowLeftOutlined } from '@ant-design/icons'
import { PageContainer } from '@ant-design/pro-components'
import { useNavigate, useParams } from 'react-router-dom'
import { getBatchAssignmentContent } from '../api/batches'
import type { AssignmentContent } from '../api/types'
import { errText } from '../shared/errorMessage'

export default function BatchPaperPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const { token } = theme.useToken()
  const [content, setContent] = useState<AssignmentContent | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const batchId = Number(id)
  const validBatchId = Number.isInteger(batchId) && batchId > 0

  const loadContent = useCallback(() => {
    if (!validBatchId) return
    setLoading(true)
    setError(null)
    getBatchAssignmentContent(batchId)
      .then(setContent)
      .catch((err) => setError(errText(err, '作业要求加载失败')))
      .finally(() => setLoading(false))
  }, [batchId, validBatchId])

  useEffect(() => {
    // 加载函数会同步置 loading；推到宏任务避免 effect 内同步 setState 级联渲染。
    const timer = window.setTimeout(loadContent, 0)
    return () => window.clearTimeout(timer)
  }, [loadContent])

  const backToContract = (
    <Button
      type="link"
      icon={<ArrowLeftOutlined />}
      onClick={() => navigate(`/batches/${id}/contract`)}
      style={{ padding: 0, height: 'auto', marginBottom: 16 }}
    >
      返回契约配置
    </Button>
  )

  if (!validBatchId) {
    return (
      <PageContainer header={{ title: '作业要求 / 试卷内容' }}>
        {backToContract}
        <Alert type="error" showIcon message="批次参数无效" description="请从契约配置页重新进入。" />
      </PageContainer>
    )
  }

  return (
    <PageContainer header={{ title: '作业要求 / 试卷内容' }}>
      {backToContract}
      {loading ? (
        <div
          style={{
            padding: 24,
            borderRadius: token.borderRadiusLG,
            background: token.colorBgContainer,
          }}
        >
          <Skeleton active paragraph={{ rows: 8 }} />
        </div>
      ) : error ? (
        <Alert
          type="error"
          showIcon
          message={error}
          action={<Button size="small" onClick={loadContent}>重试</Button>}
        />
      ) : content ? (
        <>
          {content.truncated ? (
            <Alert
              type="warning"
              showIcon
              message="内容较长，仅展示前 500 段或前 50000 字"
              style={{ marginBottom: 16 }}
            />
          ) : null}
          {content.paragraphs.length > 0 ? (
            content.paragraphs.map((paragraph, index) => (
              <Typography.Paragraph
                key={index}
                style={{
                  padding: '16px 20px',
                  marginBottom: 12,
                  borderRadius: token.borderRadiusLG,
                  background: token.colorBgContainer,
                  color: token.colorText,
                  whiteSpace: 'pre-wrap',
                  overflowWrap: 'anywhere',
                }}
              >
                {paragraph}
              </Typography.Paragraph>
            ))
          ) : (
            <div style={{ padding: 24, background: token.colorBgContainer, borderRadius: token.borderRadiusLG }}>
              <Empty description="作业要求文档没有可显示的文字段落" />
            </div>
          )}
        </>
      ) : null}
    </PageContainer>
  )
}
