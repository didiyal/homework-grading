/**
 * 应用壳（P-039 全站 UI 大改）：弃用 ProLayout，改雨课堂式自绘双区导航——
 * 左侧 70px 深色窄边栏（#31364D：顶部头像圆占位 + 中部图标菜单 home=首页 /
 * book=批次列表，图标 + 底部小字，激活项高亮）+ 顶栏（白底 50px：左侧当前页面
 * 标题 20px 粗体；右侧 = 雨课堂连接态「绿点+已连接」（可点下拉含断开连接）+
 * 36px 登录圆圈「刘」）+ 内容区（底色 #F2F4FF）。
 * 菜单路由映射不变：首页=/、批次列表=/batches（/yuketang* 记首页段）。
 * 登录圆圈纯视觉占位（零鉴权不真登录）；头像/连接态下拉唯一动作 = 断开雨课堂
 * 连接（DELETE /api/yuketang/session → 跳回 /yuketang，经 yuketangEvents 广播
 * 同步各页快照）。批次五阶段页本轮布局不动，页内保留各自 PageContainer 标题。
 */
import { useCallback, useEffect, useState } from 'react'
import { App as AntdApp, Dropdown, theme } from 'antd'
import type { MenuProps } from 'antd'
import { BookOutlined, HomeOutlined } from '@ant-design/icons'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { disconnectYuketang, getYuketangSession } from './api/yuketang'
import { errText } from './shared/errorMessage'
import { YUKETANG_SESSION_CHANGED, notifyYuketangSessionChanged } from './shared/yuketangEvents'
import {
  YKT_CARD_GRADIENTS,
  YKT_CONTENT_BG,
  YKT_SIDEBAR_ACTIVE_BG,
  YKT_SIDEBAR_AVATAR_BG,
  YKT_SIDEBAR_BG,
  YKT_SIDEBAR_TEXT,
  YKT_SIDEBAR_TEXT_MUTED,
  YKT_SIDEBAR_WIDTH,
  YKT_TOPBAR_HEIGHT,
} from './theme'
import type { YuketangSessionState } from './api/types'

/** 侧边栏图标菜单（对应原 ProLayout 静态菜单，路由映射不变） */
const NAV_ITEMS = [
  { key: '/', label: '首页', icon: <HomeOutlined /> },
  { key: '/batches', label: '批次列表', icon: <BookOutlined /> },
]

/** 批次五阶段步骤的顶栏标题（这些页页内 PageContainer 原标题保留，布局不动） */
const STEP_TITLES: Record<string, string> = {
  upload: '上传材料',
  contract: '契约配置',
  progress: '批改进度',
  results: '结果与改分',
  stats: '统计报表',
}

/** 路由 → 顶栏页面标题（yuketang 子页数据在页面内，顶栏给固定节名） */
function pageTitle(pathname: string): string {
  if (pathname === '/') return '首页'
  if (pathname === '/batches') return '批次列表'
  const step = /\/batches\/[^/]+\/([^/]+)/.exec(pathname)?.[1]
  if (step !== undefined && STEP_TITLES[step] !== undefined) return STEP_TITLES[step]
  if (/^\/yuketang\/classroom\/[^/]+\/exam\/[^/]+$/.test(pathname)) return '考试详情'
  if (/^\/yuketang\/classroom\/[^/]+$/.test(pathname)) return '班级考试列表'
  if (/^\/yuketang\/import\/[^/]+$/.test(pathname)) return '导入进度'
  if (pathname.startsWith('/yuketang')) return '长江雨课堂'
  return '作业批改学情分析'
}

/**
 * 顶栏雨课堂连接态（只读快照）：挂载/路由变化/会话广播事件时重拉 GET /session；
 * 拉取失败静默保留旧值（装饰性指示，不打扰页面主体）。
 */
function useYuketangSessionState(pathname: string): YuketangSessionState {
  const [state, setState] = useState<YuketangSessionState>('disconnected')

  const refresh = useCallback(() => {
    getYuketangSession()
      .then((s) => setState(s.state))
      .catch(() => {
        /* 静默：顶栏连接态拉取失败不弹错 */
      })
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh, pathname])

  useEffect(() => {
    window.addEventListener(YUKETANG_SESSION_CHANGED, refresh)
    return () => window.removeEventListener(YUKETANG_SESSION_CHANGED, refresh)
  }, [refresh])

  return state
}

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const app = AntdApp.useApp()
  const { token } = theme.useToken()
  const sessionState = useYuketangSessionState(location.pathname)
  const connected = sessionState === 'connected'

  /** 断开雨课堂连接（下拉唯一动作）：DELETE → 广播会话变化 → 跳回 /yuketang */
  const handleDisconnect = useCallback(() => {
    app.modal.confirm({
      title: '断开长江雨课堂连接？',
      content: '将清除已保存的登录凭证，后续长江雨课堂导入需重新扫码连接。',
      okText: '断开连接',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await disconnectYuketang()
          notifyYuketangSessionChanged()
          app.message.success('已断开连接')
          if (location.pathname !== '/yuketang') navigate('/yuketang')
        } catch (err) {
          app.message.error(errText(err, '断开连接失败'))
        }
      },
    })
  }, [app, location.pathname, navigate])

  /** 头像圆与连接态共用下拉：唯一动作 = 断开雨课堂连接（未连接时禁用，防 409 空打） */
  const sessionMenu: MenuProps = {
    items: [{ key: 'disconnect-yuketang', label: '断开雨课堂连接', disabled: !connected }],
    onClick: ({ key }) => {
      if (key === 'disconnect-yuketang') handleDisconnect()
    },
  }

  // /batches* → 批次列表项高亮；其余（首页 + 雨课堂链路，自首页进入）→ 首页项高亮
  const activeKey = location.pathname.startsWith('/batches') ? '/batches' : '/'

  return (
    <div style={{ minHeight: '100vh' }}>
      {/* —— 左侧深色窄边栏（雨课堂式图标导航，全高固定） —— */}
      <aside
        style={{
          position: 'fixed',
          top: 0,
          bottom: 0,
          left: 0,
          width: YKT_SIDEBAR_WIDTH,
          background: YKT_SIDEBAR_BG,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          zIndex: 100,
        }}
      >
        {/* 顶部头像圆（灰白占位，纯视觉） */}
        <div
          style={{
            width: 36,
            height: 36,
            borderRadius: '50%',
            background: YKT_SIDEBAR_AVATAR_BG,
            marginTop: 18,
            marginBottom: 24,
            flexShrink: 0,
          }}
        />
        <nav style={{ width: '100%', display: 'flex', flexDirection: 'column' }}>
          {NAV_ITEMS.map((item) => {
            const active = activeKey === item.key
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => navigate(item.key)}
                style={{
                  width: '100%',
                  border: 'none',
                  background: active ? YKT_SIDEBAR_ACTIVE_BG : 'transparent',
                  color: active ? YKT_SIDEBAR_TEXT : YKT_SIDEBAR_TEXT_MUTED,
                  padding: '12px 0',
                  cursor: 'pointer',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 4,
                  fontSize: 10,
                  lineHeight: 1.2,
                }}
              >
                <span style={{ fontSize: 18, lineHeight: 1 }}>{item.icon}</span>
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>
      </aside>

      {/* —— 主区：顶栏 + 内容区 —— */}
      <div
        style={{
          marginLeft: YKT_SIDEBAR_WIDTH,
          background: YKT_CONTENT_BG,
          minHeight: '100vh',
        }}
      >
        <header
          style={{
            position: 'sticky',
            top: 0,
            zIndex: 99,
            height: YKT_TOPBAR_HEIGHT,
            background: token.colorBgContainer,
            borderBottom: `1px solid ${token.colorBorderSecondary}`,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 24px',
          }}
        >
          <span style={{ fontSize: 20, fontWeight: 600, color: token.colorText }}>
            {pageTitle(location.pathname)}
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
            {/* 雨课堂连接态（已连接才显示；点击下拉含「断开连接」） */}
            {connected ? (
              <Dropdown menu={sessionMenu} trigger={['click']} placement="bottomRight">
                <button
                  type="button"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    background: 'none',
                    border: 'none',
                    cursor: 'pointer',
                    padding: 0,
                  }}
                >
                  <span
                    style={{
                      width: 8,
                      height: 8,
                      borderRadius: '50%',
                      background: token.colorSuccess,
                      display: 'inline-block',
                    }}
                  />
                  <span style={{ fontSize: 12, color: token.colorTextSecondary }}>已连接</span>
                </button>
              </Dropdown>
            ) : null}
            {/* 登录圆圈（纯视觉占位 + 字「刘」，纯渐变底）：下拉唯一动作 = 断开雨课堂连接 */}
            <Dropdown menu={sessionMenu} trigger={['click']} placement="bottomRight">
              <button
                type="button"
                aria-label="账号菜单"
                style={{
                  width: 36,
                  height: 36,
                  borderRadius: '50%',
                  border: 'none',
                  cursor: 'pointer',
                  padding: 0,
                  background: YKT_CARD_GRADIENTS[0],
                  color: YKT_SIDEBAR_TEXT,
                  fontSize: 14,
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                刘
              </button>
            </Dropdown>
          </div>
        </header>
        <main>
          <Outlet />
        </main>
      </div>
    </div>
  )
}
