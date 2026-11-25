/**
 * 应用壳：ProLayout 侧边栏（layout="side"，siderWidth 216）+ 路由出口。
 * 静态菜单树 + useLocation 联动高亮（frontend-design.md §1）。
 */
import { BookOutlined, HomeOutlined } from '@ant-design/icons'
import { ProLayout } from '@ant-design/pro-components'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import type { ProLayoutProps } from '@ant-design/pro-components'

// 静态菜单（v0.2.0）：首页（封面分流页）+ 批次列表两个真实业务页；
// 五阶段工作区页（上传/契约/批改/改分/统计）与雨课堂链路页在各自上下文内，
// 通过首页入口进入，不进全局菜单
const MENU_ROUTE: ProLayoutProps['route'] = {
  path: '/',
  routes: [
    { path: '/', name: '首页', icon: <HomeOutlined /> },
    { path: '/batches', name: '批次列表', icon: <BookOutlined /> },
  ],
}

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()

  return (
    <ProLayout
      layout="side"
      siderWidth={216}
      title="作业批改学情分析"
      logo={false}
      route={MENU_ROUTE}
      location={{ pathname: location.pathname }}
      menuItemRender={(item, dom) => (
        <a onClick={() => item.path && navigate(item.path)}>{dom}</a>
      )}
      avatarProps={false}
      fixSiderbar
    >
      <Outlet />
    </ProLayout>
  )
}
