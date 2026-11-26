/**
 * 封面分流页（v0.2.0 delta FR-V020-01；P-039 全站 UI 大改改版）：
 * 「历史批次」整卡删除（批次入口保留在左侧边栏「批次列表」图标）；
 * 「长江雨课堂导入 / 手动上传」双卡改雨课堂课程渐变卡形态——渐变横幅（紫=雨课堂
 * 链路 / 橙=手动上传）、圆角 12px、白字标题 + 底部一行说明、整卡可点，每行 3 张
 * （md 以下响应式降列），高度 142px，间距 16px。分流职责不变：点「手动上传」直接
 * 进入既有上传页（v0.1.x 全套行为不变），点「长江雨课堂导入」进 /yuketang。
 */
import { Col, Row } from 'antd'
import { useNavigate } from 'react-router-dom'
import { YKT_CARD_GRADIENTS, YKT_CARD_HEIGHT, YKT_CARD_TEXT, YKT_CARD_TEXT_SOFT } from '../theme'

/** 入口卡（雨课堂课程渐变卡形态）：标题 + 底部说明行 + 目标路由 */
interface HomeEntry {
  title: string
  description: string
  gradient: string
  to: string
}

const ENTRIES: HomeEntry[] = [
  {
    title: '长江雨课堂导入',
    description: '连接后选择班级与考试，自动生成三材料并创建批次',
    gradient: YKT_CARD_GRADIENTS[0],
    to: '/yuketang',
  },
  {
    title: '手动上传',
    description: '上传本地 zip/xlsx 三材料，沿用原有上传与批改流程',
    gradient: YKT_CARD_GRADIENTS[1],
    to: '/batches/new/upload',
  },
]

export default function HomePage() {
  const navigate = useNavigate()

  return (
    <div style={{ padding: '24px 40px' }}>
      <Row gutter={[16, 16]}>
        {ENTRIES.map((entry) => (
          <Col key={entry.title} xs={24} md={12} lg={8}>
            <button
              type="button"
              onClick={() => navigate(entry.to)}
              style={{
                width: '100%',
                height: YKT_CARD_HEIGHT,
                borderRadius: 12,
                border: 'none',
                background: entry.gradient,
                color: YKT_CARD_TEXT,
                padding: '20px 24px',
                cursor: 'pointer',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'flex-start',
                justifyContent: 'space-between',
                textAlign: 'left',
                transition: 'filter 0.2s',
              }}
              onMouseEnter={(e) => {
                e.currentTarget.style.filter = 'brightness(1.06)'
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.filter = ''
              }}
            >
              <span style={{ fontSize: 20, fontWeight: 600, lineHeight: 1.4 }}>{entry.title}</span>
              <span style={{ fontSize: 13, color: YKT_CARD_TEXT_SOFT, lineHeight: 1.5 }}>
                {entry.description}
              </span>
            </button>
          </Col>
        ))}
      </Row>
    </div>
  )
}
