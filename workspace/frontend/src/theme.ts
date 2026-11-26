/**
 * theme tokens 单处定义（frontend-design.md §2 原样落盘；P-039 全站 UI 大改起
 * 主色与布局常量改用雨课堂实测值，取证见 docs/development/v0.2.0/yuketang-style-spec.md）。
 * ConfigProvider 只在 main.tsx 消费 themeConfig；雨课堂布局/渐变常量从此文件引用，
 * 禁止组件散落写死色值。
 */
import type { ThemeConfig } from 'antd'

/** 雨课堂主蓝（规范 §1 实测 rgb(15,85,223)：激活 tab/链接/主按钮） */
export const YKT_PRIMARY = '#0F55DF'

/** 左侧深色窄边栏：底色 / 宽度 / 深底文字体系（仅侧边栏使用） */
export const YKT_SIDEBAR_BG = '#31364D'
export const YKT_SIDEBAR_WIDTH = 70
export const YKT_SIDEBAR_TEXT = '#FFFFFF'
export const YKT_SIDEBAR_TEXT_MUTED = 'rgba(255, 255, 255, 0.65)'
export const YKT_SIDEBAR_ACTIVE_BG = 'rgba(255, 255, 255, 0.14)'
/** 侧栏顶部头像圆占位底（灰白） */
export const YKT_SIDEBAR_AVATAR_BG = '#F0F1F6'

/** 渐变卡文字体系：主文字白 + 底部说明/元信息半透明白（雨课堂课程卡形态） */
export const YKT_CARD_TEXT = '#FFFFFF'
export const YKT_CARD_TEXT_SOFT = 'rgba(255, 255, 255, 0.92)'

/** 内容区页面底色（规范 §1 实测淡蓝灰 rgb(242,244,255)） */
export const YKT_CONTENT_BG = '#F2F4FF'

/** 顶栏高度（规范 §2：白底，内容高约 50px） */
export const YKT_TOPBAR_HEIGHT = 50

/**
 * 课程/班级渐变横幅卡：高度 142px（实测 451×142、圆角 12px、无边框无阴影）。
 * 四色按序循环（紫/橙/蓝/青，角度 94.27deg；紫/橙为实测原值，蓝/青为规范目测值）。
 */
export const YKT_CARD_HEIGHT = 142
export const YKT_CARD_GRADIENTS: string[] = [
  'linear-gradient(94.27deg, #7C7EFB 7.07%, #B194FE 93.08%)',
  'linear-gradient(94.27deg, #FF8158 7.07%, #FF9580 93.08%)',
  'linear-gradient(94.27deg, #3F8CFF 7.07%, #5BA0F5 93.08%)',
  'linear-gradient(94.27deg, #12B886 7.07%, #38D9A9 93.08%)',
]

/** 班级页头部横幅（规范 §3：白→淡蓝渐变，高约 110px） */
export const YKT_CLASS_BANNER_GRADIENT = 'linear-gradient(94.27deg, #FFFFFF 0%, #DCE9FB 100%)'

export const themeConfig: ThemeConfig = {
  token: {
    colorPrimary: YKT_PRIMARY, // 雨课堂蓝（P-039 单源，主按钮/链接/激活态全局生效）
    borderRadius: 8, // Linear/Vercel 式柔和卡片
    borderRadiusLG: 12,
    colorBgLayout: YKT_CONTENT_BG, // 内容区页面底色（雨课堂实测）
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
