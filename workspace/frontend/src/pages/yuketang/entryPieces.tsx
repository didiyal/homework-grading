/**
 * yuketang 条目卡共享视觉原子（P-039 一比一仿雨课堂班级教学日志页）：
 * 「考试」描边胶囊标签（浅蓝底/蓝字）与统计大数字块（大数字 + 小灰字标签）。
 * 考试列表页与考试详情页共用，保证条目卡视觉体系单源；颜色全部走 AntD token
 * （colorPrimary 单源在 theme.ts，禁止散落写死色值）。
 */
import { theme } from 'antd'

/** 「考试」描边胶囊标签（浅蓝底 + 蓝字 + 描边） */
export function ExamKindPill({ text }: { text: string }) {
  const { token } = theme.useToken()
  return (
    <span
      style={{
        display: 'inline-block',
        padding: '1px 10px',
        borderRadius: 4,
        fontSize: 12,
        lineHeight: '20px',
        color: token.colorPrimary,
        background: token.colorPrimaryBg,
        border: `1px solid ${token.colorPrimaryBorder}`,
        whiteSpace: 'nowrap',
      }}
    >
      {text}
    </span>
  )
}

/** 统计大数字块：数值 26px + 小灰字标签（雨课堂「未完成人数/完成人数」形态） */
export function StatNumber({ value, label }: { value: number | string | null; label: string }) {
  const { token } = theme.useToken()
  return (
    <div style={{ textAlign: 'center', minWidth: 56 }}>
      <div style={{ fontSize: 26, lineHeight: 1.3, color: token.colorText }}>{value ?? '-'}</div>
      <div style={{ fontSize: 12, marginTop: 2, color: token.colorTextSecondary }}>{label}</div>
    </div>
  )
}
