import { StrictMode } from 'react'
import type { ComponentType } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, App as AntdApp } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { createBrowserRouter, RouterProvider, useParams } from 'react-router-dom'
import { themeConfig } from './theme'
import App from './App'
import BatchListPage from './pages/BatchListPage'
import UploadPage from './pages/UploadPage'
import ContractPage from './pages/ContractPage'
import ProgressPage from './pages/ProgressPage'
import ResultsPage from './pages/ResultsPage'
import StatsPage from './pages/StatsPage'

/**
 * 路由参数变化时强制重挂载页面组件（2026-11-17 上传页 bug 修补）：
 * React Router 对同一路由段的 :id 参数变化复用组件实例（不重挂载），
 * 页面内部状态会残留上一批次/「新建」流程的值（上传页 fileLists/batchId
 * 残留导致三槽全显「已上传」且门闩把材料传进旧批次）。用 key=参数 JSON
 * 让 id 变化必然走全新挂载；五个 :id 页面统一生效，跨批次导航时
 * ProgressPage 的轮询定时器也随卸载清理。
 */
function RoutedPage({ Component }: { Component: ComponentType }) {
  const params = useParams()
  return <Component key={JSON.stringify(params)} />
}

/**
 * 路由树（react-router-dom v7 createBrowserRouter）：
 * App = ProLayout 壳；六页全量挂载（frontend-design.md §4 映射表）；
 * :id 页面包 RoutedPage（id 变化强制重挂载，见上注释）。
 */
const router = createBrowserRouter([
  {
    path: '/',
    element: <App />,
    children: [
      { index: true, element: <BatchListPage /> },
      { path: 'batches/:id/upload', element: <RoutedPage Component={UploadPage} /> },
      { path: 'batches/:id/contract', element: <RoutedPage Component={ContractPage} /> },
      { path: 'batches/:id/progress', element: <RoutedPage Component={ProgressPage} /> },
      { path: 'batches/:id/results', element: <RoutedPage Component={ResultsPage} /> },
      { path: 'batches/:id/stats', element: <RoutedPage Component={StatsPage} /> },
    ],
  },
])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* theme tokens 单处定义（§2）；AntdApp 提供 message/Modal 上下文 */}
    <ConfigProvider theme={themeConfig} locale={zhCN}>
      <AntdApp>
        <RouterProvider router={router} />
      </AntdApp>
    </ConfigProvider>
  </StrictMode>,
)
