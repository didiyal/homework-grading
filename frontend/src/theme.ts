/**
 * theme tokens 单处定义（frontend-design.md §2 原样落盘）。
 * ConfigProvider 只在 main.tsx 消费这里，禁止其他文件再散落主题色。
 *
 * 阴影策略学 Linear：默认 boxShadow 关掉、用 colorBorderSecondary 1px 描边；
 * 页标题用 PageContainer 默认 20px，指标卡数值用 Statistic 默认 24px，不发明字号。
 */
import type { ThemeConfig } from 'antd'

export const themeConfig: ThemeConfig = {
  token: {
    colorPrimary: '#2f54eb', // geekblue-6 学术靛蓝（Stripe 气质），比默认 #1677ff 沉稳
    borderRadius: 8, // Linear/Vercel 式柔和卡片
    borderRadiusLG: 12,
    colorBgLayout: '#f6f7f9', // Semi 式冷灰页面底，与卡片白底仅一层对比（勿多层灰）
    fontSize: 14,
    fontFamily:
      "-apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
  },
  components: {
    // 密度调优留给 ProTable options.density（§2 原文：Table 只关阴影描边）
    Table: {
      colorBorderSecondary: '#f0f0f0',
    },
  },
}
