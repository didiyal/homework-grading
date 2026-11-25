/**
 * 封面分流页（v0.2.0 delta FR-V020-01，新默认首页）：
 * 两张入口卡片分流——「长江雨课堂导入」/「手动上传」；封面页本身不含任何长江雨课堂
 * 交互，只做路径分流；点「手动上传」直接进入既有上传页（v0.1.x 全套行为不变）。
 * 历史批次列表经下方入口 + 导航菜单「批次列表」常驻可达（AC-V020-01）。
 * 卡片网格照 StatsPage 的 ProCard gutter + colSpan 先例。
 */
import { ArrowRightOutlined, BookOutlined, QrcodeOutlined, UploadOutlined } from '@ant-design/icons'
import { Button, Space, Typography } from 'antd'
import { PageContainer, ProCard } from '@ant-design/pro-components'
import { useNavigate } from 'react-router-dom'

export default function HomePage() {
  const navigate = useNavigate()

  return (
    <PageContainer header={{ title: '首页' }}>
      <ProCard gutter={16} style={{ marginBottom: 16 }}>
        <ProCard
          colSpan={{ xs: 24, md: 12 }}
          title={
            <Space size={8}>
              <QrcodeOutlined />
              长江雨课堂导入
            </Space>
          }
          headerBordered
        >
          <Typography.Paragraph type="secondary">
            连接长江雨课堂后选择班级与考试，系统自动生成作业要求、花名册与提交包三材料并创建批次，无需手动上传本地文件。
          </Typography.Paragraph>
          <Button
            type="primary"
            icon={<ArrowRightOutlined />}
            onClick={() => navigate('/yuketang')}
          >
            进入长江雨课堂导入
          </Button>
        </ProCard>

        <ProCard
          colSpan={{ xs: 24, md: 12 }}
          title={
            <Space size={8}>
              <UploadOutlined />
              手动上传
            </Space>
          }
          headerBordered
        >
          <Typography.Paragraph type="secondary">
            上传本地 zip/xlsx 三材料（作业要求 / 提交包 zip / 花名册 xlsx），沿用原有上传与批改流程。
          </Typography.Paragraph>
          <Button icon={<ArrowRightOutlined />} onClick={() => navigate('/batches/new/upload')}>
            去手动上传
          </Button>
        </ProCard>
      </ProCard>

      <ProCard
        title={
          <Space size={8}>
            <BookOutlined />
            历史批次
          </Space>
        }
        headerBordered
        extra={
          <Button type="link" onClick={() => navigate('/batches')}>
            查看批次列表
          </Button>
        }
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
          长江雨课堂导入与手动上传创建的全部批次都在「批次列表」中查看状态与管理；也可从左侧导航菜单进入。
        </Typography.Paragraph>
      </ProCard>
    </PageContainer>
  )
}
