/**
 * 页 5 统计页（frontend-design.md §4）：
 * ProCard + Statistic 指标卡（提交/缺交/最高/最低/均分/待复核）
 * + @ant-design/plots Column 画 score_dist 五段分布（hover Tooltip 人数+占比）
 * + Empty 兜底 + 导出 Button(primary, DownloadOutlined)
 * （GET export.xlsx 用 blob 下载——client.downloadFile，不装 file-saver）。
 * 指标卡 loading 骨架。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { App as AntdApp, Button, Empty, Skeleton, Space, Statistic, Typography } from 'antd'
import { Column } from '@ant-design/plots'
import type { ColumnConfig } from '@ant-design/plots'
import { DownloadOutlined, ReloadOutlined } from '@ant-design/icons'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { useParams } from 'react-router-dom'
import StepBar from '../components/StepBar'
import { downloadFile, get } from '../api/client'
import type { BatchDetail, Stats } from '../api/types'

export default function StatsPage() {
  const { id = '' } = useParams()
  const { message } = AntdApp.useApp()
  const [stats, setStats] = useState<Stats | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [exporting, setExporting] = useState(false)

  // 批次状态（StepBar done 全步可点判定用；拉取失败不影响主流程）
  const [batchStatus, setBatchStatus] = useState<string | null>(null)
  useEffect(() => {
    void (async () => {
      try {
        const data = await get<BatchDetail>(`/api/batches/${id}`)
        setBatchStatus(data.status)
      } catch {
        // 忽略：StepBar 退化为仅前序可点
      }
    })()
  }, [id])

  const loadStats = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const data = await get<Stats>(`/api/batches/${id}/stats`)
      setStats(data)
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '统计加载失败')
    } finally {
      setLoading(false)
    }
  }, [id])

  useEffect(() => {
    void loadStats()
  }, [loadStats])

  /** 导出 xlsx（blob → ObjectURL → a[download]，client.downloadFile 统一封装） */
  const handleExport = async () => {
    setExporting(true)
    try {
      const name = `批改结果-${stats?.batch_name ?? `批次${id}`}.xlsx`
      await downloadFile(`/api/batches/${id}/export.xlsx`, name)
      message.success('已开始下载')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '导出失败')
    } finally {
      setExporting(false)
    }
  }

  // score_dist → Column 数据（后端 BANDS 顺序即五段；无成绩时 Empty 兜底）
  const distData = useMemo(() => {
    if (!stats) return []
    return Object.entries(stats.score_dist).map(([band, count]) => ({ band, count }))
  }, [stats])

  const totalScored = distData.reduce((s, d) => s + d.count, 0)

  const columnConfig: ColumnConfig = {
    data: distData,
    xField: 'band',
    yField: 'count',
    axis: {
      x: { title: '分数段' },
      y: { title: '人数' },
    },
    // hover Tooltip：人数 + 占比（占比用自定义 item 基于 y 与总计计算）
    tooltip: {
      items: [
        { channel: 'y', name: '人数' },
        {
          // 占比列：G2 5 item 支持 field 回调
          field: (d: { band: string; count: number }) =>
            totalScored > 0
              ? `${((d.count / totalScored) * 100).toFixed(1)}%`
              : '-',
          name: '占比',
        },
      ],
    },
    style: {
      // 分段柱最大宽度，避免少量数据时柱子过宽；顶部圆角呼应 borderRadius 主题
      maxWidth: 64,
      radiusTopLeft: 4,
      radiusTopRight: 4,
    },
  }

  /** 指标卡（六项：提交/缺交/最高/最低/均分/待复核） */
  const metricCards = [
    { title: '提交数', value: stats?.submitted ?? 0, danger: false },
    { title: '缺交数', value: stats?.missing ?? 0, danger: (stats?.missing ?? 0) > 0 },
    { title: '最高分', value: stats?.max ?? '-', danger: false },
    { title: '最低分', value: stats?.min ?? '-', danger: false },
    { title: '均分', value: stats?.avg ?? '-', danger: false },
    {
      title: '待复核',
      value: stats?.pending_review ?? 0,
      danger: (stats?.pending_review ?? 0) > 0,
    },
  ]

  return (
    <PageContainer
      header={{
        title: '统计报表',
        extra: [
          <Space key="actions">
            <Button icon={<ReloadOutlined />} onClick={() => void loadStats()}>
              刷新
            </Button>
            <Button
              type="primary"
              icon={<DownloadOutlined />}
              loading={exporting}
              onClick={() => void handleExport()}
            >
              导出 Excel
            </Button>
          </Space>,
        ],
      }}
    >
      <StepBar batchId={id} current="stats" status={batchStatus} />

      {loading ? (
        // 指标卡 loading 骨架（§4）
        <ProCard gutter={16} style={{ marginBottom: 16 }}>
          <ProCard colSpan={{ md: 24, lg: 12 }}>
            <Skeleton active />
          </ProCard>
          <ProCard colSpan={{ md: 24, lg: 12 }}>
            <Skeleton active />
          </ProCard>
        </ProCard>
      ) : loadError ? (
        <Empty description={loadError}>
          <Button onClick={() => void loadStats()}>重试</Button>
        </Empty>
      ) : (
        <>
          <ProCard gutter={16} style={{ marginBottom: 16 }}>
            {metricCards.map((m) => (
              <ProCard key={m.title} colSpan={{ xs: 12, md: 8, lg: 4 }} headerBordered>
                <Statistic
                  title={m.title}
                  value={m.value}
                  valueStyle={m.danger ? { color: '#cf1322' } : undefined}
                />
              </ProCard>
            ))}
          </ProCard>

          <ProCard title="分数段分布" headerBordered>
            {totalScored === 0 ? (
              <Empty description="暂无成绩数据（批次尚未完成批改）" />
            ) : (
              <>
                <Column {...columnConfig} height={360} />
                <Typography.Text type="secondary">
                  计分人数 {totalScored}
                  {stats && Object.keys(stats.abnormal_by_status).length > 0
                    ? `；异常分类：${Object.entries(stats.abnormal_by_status)
                        .map(([k, v]) => `${k}×${v}`)
                        .join('、')}`
                    : '；无异常'}
                </Typography.Text>
              </>
            )}
          </ProCard>
        </>
      )}
    </PageContainer>
  )
}
