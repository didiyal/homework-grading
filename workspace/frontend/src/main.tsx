import { StrictMode } from 'react'
import type { ComponentType } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, App as AntdApp } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { createBrowserRouter, RouterProvider, useLocation } from 'react-router-dom'
import { themeConfig } from './theme'
import App from './App'
import HomePage from './pages/HomePage'
import YuketangPage from './pages/YuketangPage'
import ExamListPage from './pages/yuketang/ExamListPage'
import ExamDetailPage from './pages/yuketang/ExamDetailPage'
import ExamPaperPage from './pages/yuketang/ExamPaperPage'
import ImportProgressPage from './pages/yuketang/ImportProgressPage'
import BatchListPage from './pages/BatchListPage'
import UploadPage from './pages/UploadPage'
import ContractPage from './pages/ContractPage'
import BatchPaperPage from './pages/BatchPaperPage'
import ProgressPage from './pages/ProgressPage'
import ResultsPage from './pages/ResultsPage'
import StatsPage from './pages/StatsPage'

/**
 * 路由身份变化时强制重挂载页面组件（2026-11-17 上传页 bug 修补；2026-11-18
 * key 口径改版）：
 * React Router 对同一路由段的 :id 参数变化复用组件实例（不重挂载），
 * 页面内部状态会残留上一批次/「新建」流程的值（上传页 fileLists/batchId
 * 残留导致三槽全显「已上传」且门闩把材料传进旧批次）。用 key=pathname 语义
 * 让跨批次导航必然走全新挂载；五个 :id 页面统一生效，跨批次导航时
 * ProgressPage 的轮询定时器也随卸载清理。
 *
 * key 取「批次身份」而非原始 :id 参数 JSON：/batches/new/* 归一为 'new'，
 * /batches/<数字>/* 归一为该数字。new 流程内上传页不再 replaceState 换地址
 * （2026-11-18 连续上传竞态修补），地址保持 /batches/new/upload，key 不变、
 * 组件不重挂载，AntD Upload 在途状态不被掐断；门闩 navigate 进
 * /batches/{id}/contract 时才换地址重挂载（此时上传已全部完成，无害）。
 * v0.2.0 分页（2026-11-25）：/yuketang/* 三条子路由不在 /batches 前缀内，
 * key=pathname——班级/考试/导入批次参数变化必换 pathname，重挂载语义与批次页一致
 * （导入重试换新 batch_id 即整体重挂载，进度视图零残留）。
 */
function RoutedPage({ Component }: { Component: ComponentType }) {
  const { pathname } = useLocation()
  // /batches/:id/<step> → id 段；'new' 归一为固定键，数字批次按 id 区分
  const match = /^\/batches\/([^/]+)\//.exec(pathname)
  const routeKey = match ? (match[1] === 'new' ? 'new' : match[1]) : pathname
  return <Component key={routeKey} />
}

/**
 * 路由树（react-router-dom v7 createBrowserRouter）：
 * App = 雨课堂式自绘布局壳（P-039：窄边栏 + 顶栏，替代原 ProLayout）；六页全量挂载（frontend-design.md §4 映射表）；
 * v0.2.0：index 改封面分流页 HomePage，批次列表挪 /batches（老书签 /batches/:id/*
 * 五页路径全保留不 404）；新增 /yuketang 雨课堂链路页 + 其三条分页子路由
 * （考试列表/考试详情/导入进度，2026-11-25 用户批注「类似雨课堂一样进入新的页面」）。
 * :id 页面包 RoutedPage（id 变化强制重挂载，见上注释）。
 */
const router = createBrowserRouter([
  {
    path: '/',
    element: <App />,
    children: [
      { index: true, element: <HomePage /> },
      { path: 'batches', element: <RoutedPage Component={BatchListPage} /> },
      { path: 'batches/:id/upload', element: <RoutedPage Component={UploadPage} /> },
      { path: 'batches/:id/contract', element: <RoutedPage Component={ContractPage} /> },
      { path: 'batches/:id/paper', element: <RoutedPage Component={BatchPaperPage} /> },
      { path: 'batches/:id/progress', element: <RoutedPage Component={ProgressPage} /> },
      { path: 'batches/:id/results', element: <RoutedPage Component={ResultsPage} /> },
      { path: 'batches/:id/stats', element: <RoutedPage Component={StatsPage} /> },
      { path: 'yuketang', element: <RoutedPage Component={YuketangPage} /> },
      {
        path: 'yuketang/classroom/:classroom_id',
        element: <RoutedPage Component={ExamListPage} />,
      },
      {
        path: 'yuketang/classroom/:classroom_id/exam/:exam_id',
        element: <RoutedPage Component={ExamDetailPage} />,
      },
      {
        path: 'yuketang/classroom/:classroom_id/exam/:exam_id/paper',
        element: <RoutedPage Component={ExamPaperPage} />,
      },
      {
        path: 'yuketang/import/:batch_id',
        element: <RoutedPage Component={ImportProgressPage} />,
      },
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
