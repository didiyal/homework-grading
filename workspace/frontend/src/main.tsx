import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, App as AntdApp } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { createBrowserRouter, RouterProvider } from 'react-router-dom'
import { themeConfig } from './theme'
import App from './App'
import BatchListPage from './pages/BatchListPage'
import UploadPage from './pages/UploadPage'
import ContractPage from './pages/ContractPage'
import ProgressPage from './pages/ProgressPage'
import ResultsPage from './pages/ResultsPage'
import StatsPage from './pages/StatsPage'

/**
 * 路由树（react-router-dom v7 createBrowserRouter）：
 * App = ProLayout 壳；六页全量挂载（frontend-design.md §4 映射表）。
 */
const router = createBrowserRouter([
  {
    path: '/',
    element: <App />,
    children: [
      { index: true, element: <BatchListPage /> },
      { path: 'batches/:id/upload', element: <UploadPage /> },
      { path: 'batches/:id/contract', element: <ContractPage /> },
      { path: 'batches/:id/progress', element: <ProgressPage /> },
      { path: 'batches/:id/results', element: <ResultsPage /> },
      { path: 'batches/:id/stats', element: <StatsPage /> },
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
