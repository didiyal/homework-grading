# v0.1.0 前端设计（frontend-design）

> 依据：大厂设计调研（2026-11-16 实抓 npm/官网核实）+ 后端 API 面（2026-11-16 审查通读）。
> 契约来源：FR×23 / AC×18（product/v0.1.0/）；技术栈锁定 D-17/D-18（React 18 + Vite + AntD）。
> 本文 = 前端开发卡的实施权威；组件名与版本均经核实，开发时不得凭记忆替换。

## 0. 版本红线（先读）

| 包 | 锁定版本 | 红线说明 |
|---|---|---|
| `antd` | **5.29.3** | **禁止装 6.x**：v6 已发布（latest=6.7.0），但 pro-components 2.8.10 的 peer 实抓仅支持 `^4.24.15 \|\| ^5.11.2`，装 6 = ProTable/ProLayout 行为无保障 |
| `@ant-design/pro-components` | **2.8.10** | ProLayout/PageContainer/ProTable/ProForm/StepsForm/ModalForm 全部来自它 |
| `@ant-design/plots` | ^2.6.8 | 统计页分布图（G2 5 内核）；**不装 `@ant-design/charts`**（多拖关系图依赖，用不到） |
| `react-router-dom` | ^7 | SPA 路由 + ProLayout location 联动 |
| `@ant-design/icons` | ^6 | 直接 import 图标须显式声明 |
| `dayjs` | ^1 | antd 内置依赖，时间戳展示复用 |
| dev | vite + @vitejs/plugin-react + typescript | 标准 Vite 脚手架 |

图表选型记录：echarts 否决（全量 387kB gzip，默认视觉与 AntD 克制风不搭）；recharts 备选；@ant-design/plots 与 AntD 色板同源，零样式调试。

## 1. 布局框架

**ProLayout `layout="side"`（siderWidth 216）+ 每页 PageContainer**，理由：五页是「强流程但非一次性」——老师改完分会回统计页、批改失败会回上传页，纯向导会锁死路径；侧边栏是工具型后台的信息容量正解，ProLayout 自带面包屑/折叠/菜单高亮零成本。

- 页内顶部 `Steps(size="small")` 五段进度：上传→契约→批改→改分→统计（已完成阶段可点击回跳）；
- 路由：react-router-dom v7，`useLocation()` 传 ProLayout `location`，`route` 静态菜单树；
- 首页 = **批次列表页**（见 §5 P0，依赖后端修补卡），点击批次进入其五阶段工作区。

## 2. theme tokens（ConfigProvider 单处定义，src/theme.ts）

```ts
theme={{
  token: {
    colorPrimary: '#2f54eb',      // geekblue-6 学术靛蓝（Stripe 气质），比默认 #1677ff 沉稳
    borderRadius: 8,              // Linear/Vercel 式柔和卡片
    borderRadiusLG: 12,
    colorBgLayout: '#f6f7f9',     // Semi 式冷灰页面底，与卡片白底仅一层对比（勿多层灰）
    fontSize: 14,                 // 不发明字号：页标题用 PageContainer 默认 20px，
                                  // 指标卡数值用 Statistic 默认 24px
    fontFamily: "-apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
  },
  components: { Table: { /* 密度调优留给 ProTable options.density */ } },
}}
```

阴影策略学 Linear：默认 boxShadow 关掉、用 `colorBorderSecondary` 1px 描边；留白沿 PageContainer 默认（24/40）不再加密。

## 3. API 接入约定

后端统一响应：成功 `{"ok": true, ...}`；失败 `{"ok": false, "code", "message"}`（AppError 口径）。

- `src/api/client.ts`：单一 fetch 封装——JSON 解析 → `ok===false` 抛出 `{code, message}` → 页面层 `message.error(err.message)`；**禁止各页自行 fetch**；
- **`PUT /api/contracts/{id}` 是同步 LLM 调用（实测 ~10s）**：按钮必须 loading + 文案「正在生成合并契约…」，严禁重复提交；
- **改分越界返回 400（不是 422）**：error message 已含中文提示，直接透出；
- **`GET .../export.xlsx` 是二进制**：`window.open()` 或 blob 下载，严禁按 JSON 解析；
- **进度轮询**：显式 `setInterval(2000)` 调 progress 后刷新表格（不依赖 ProTable 内建 polling）；组件卸载必须 clearInterval；
- 上传端点字段名是 **`file`**（multipart/form-data），可选 `batch_id`。

## 4. 五页组件映射（开发任务分解依据）

| 页面 | 路由 | 核心组件 | 对接 API | 要点 |
|---|---|---|---|---|
| **0 批次列表** | `/` | ProTable（search=false，列：名称/状态 Tag/三材料勾选/创建时间/操作） | `GET /api/batches`（**P0 修补卡**）；`DELETE`/`PATCH rename`（**P0**） | 新建批次=进入上传页；running 行禁删 |
| **1 上传页** | `/batches/:id/upload` | PageContainer + ProCard 三栏 + 3×`Upload.Dragger`（accept=.docx,.pdf/.zip/.xlsx；`beforeUpload` 校验扩展名+大小，`customRequest` 走 client；fileList 受控回显）+ 底部「完成上传，配置契约」 | `POST /api/uploads/{assignment\|submissions\|roster}`（字段 `file`+`batch_id`）；`GET /api/batches/{id}`（materials 置灰）；对账预览 `GET /api/rosters/{roster_id}` | 缺任一材料按钮 disabled；三材料齐备后 `POST /api/batches`（门闩）确认进入契约页 |
| **2 契约配置页** | `/batches/:id/contract` | `StepsForm` 三步：① ProForm 表单（assignment_type Radio=报告类/编程类、severity Radio=宽松/适中/严格、base_score Digit、topic_keywords `ProFormSelect mode="tags"`+候选特征词、extra_requirements TextArea）→ ② 合并契约预览（`Descriptions(bordered, column=1)` + `Alert(info)` 标注 AI 已合并 + dimension_overrides 用 Tag 标注增/降权维度）→ ③ 确认门（`ProFormCheckbox`「我已核对全部条款」+ 自定义 validator，不勾不跳步） | `PUT /api/contracts/{id}`（~10s LLM）；`GET /api/contracts/{id}`；`POST /api/contracts/{id}/confirm` | PUT 后 confirmed 重置 false（后端语义），确认门必须重走；确认提交再叠 `Modal.confirm` |
| **3 批改进度页** | `/batches/:id/progress` | 顶部 `Progress` 总进度 + `Statistic`（完成/失败计数）；主体 ProTable（学生状态 Tag：success=已批/processing=排队/error=失败）；失败卡独立 ProTable（error_message 列 `Typography.Text(danger)`）；终态 `Result(status="success")` + CTA 去改分/去统计 | `POST /api/batches/{id}/start`；`GET /api/batches/{id}/progress`（2s 轮询：status/done/total/current_sid/failures） | start 前 Modal.confirm；403/409 的 code/message 透出（契约未确认→引导回契约页）；对账三分组（present/missing/extra）在此页 Tab 展示：`GET /api/batches/{id}/reconciliation` |
| **4 结果改分页** | `/batches/:id/results` | ProTable：分数列 sorter、异常行 `rowClassName` 整行高亮（base_only=true → warning 浅底）、状态 Tag 四色（正常绿/异常橙/失败红/已人工改分蓝）；改分 `ModalForm`（trigger=行内「改分」link；new_score/new_comment；前端先拦 0-100，后端 400 兜底）；复核清单 Tab = `GET .../review`；顶部 `Statistic` 快照 | `GET /api/batches/{id}/results`（base_only 整行高亮）；`PATCH /api/grades/{grade_id}`（改分留痕，前端展示机器分≠人工分）；`GET /api/batches/{id}/review` | 改分记录展示「原分→新分」；导出按钮常驻（见页 5） |
| **5 统计页** | `/batches/:id/stats` | `ProCard` 组合 `Statistic` 指标卡（提交/缺交/最高/最低/均分/待复核）；`@ant-design/plots` `Column` 画 score_dist 五段分布（hover Tooltip 人数+占比）；无数据 `Empty`；导出 `Button(primary, DownloadOutlined)` | `GET /api/batches/{id}/stats`；`GET /api/batches/{id}/export.xlsx`（blob 下载） | 指标卡 loading 骨架 |

## 5. 依赖后端修补卡（P0，已拍板要做）

| 端点 | 用途 | 前端消费点 |
|---|---|---|
| `GET /api/batches` | 批次列表 | 页 0 数据源（ProTable request） |
| `DELETE /api/batches/{id}` | 删除批次（running 禁删，done 二次确认） | 页 0 操作列 |
| `PATCH /api/batches/{id}` | 重命名批次 | 页 0 操作列（解决「未命名批次-XXX」积累） |
| 对账自动挂载 | parse 后 reconcile 幂等执行 | 页 3 对账 Tab 无需老师手动触发 |

**前端开工次序**：修补卡先行（否则页 0 没数据源）；前端骨架与页 1~5 可并行开发（client.ts 按 §3 约定先行，页 0 的 request 留 TODO）。

## 6. 工程结构（Vite 标准最小化）

```text
workspace/frontend/        # 2026-11-16 起前后端代码统一在 workspace/ 下
  package.json  vite.config.ts  tsconfig.json
  vite.config.ts 内 dev proxy：'/api' → http://127.0.0.1:8000（生产同域部署免 CORS）
  src/
    main.tsx          # ConfigProvider(theme) + AntdApp + RouterProvider
    theme.ts          # §2 tokens 单处定义
    App.tsx           # ProLayout（route 静态菜单）+ 路由出口
    api/client.ts     # §3 单一封装（零新增依赖，不用 axios）
    api/types.ts      # Batch/Contract/ResultRow/Progress/Stats 类型
    pages/BatchListPage.tsx  UploadPage.tsx  ContractPage.tsx
         ProgressPage.tsx  ResultsPage.tsx  StatsPage.tsx
    components/StepBar.tsx   # 五段 Steps（共享）
```

- TypeScript 全量（严格模式）；组件库 TS 类型完整，不写 any 兜底；
- 状态管理不引入 redux/zustand——五页数据各自 request，跨页传递仅 batch_id（URL 参数），ProForm 表单实例自治。

## 7. 验收对照（开发完成定义）

- 页 0~5 全部可走通：上传三材料 → 契约配置+确认 → start 批改 → 2s 轮询推进 → 结果改分留痕 → 统计+导出 xlsx（对齐 AC-01~08/15~17 主干）；
- 异常路径可见：缺材料按钮 disabled、403/409 引导正确、改分越界 400 透出、base_only 整行高亮（AC-13/19）；
- `npm run build` 零 TS 报错；后端未起时代码不崩（client 统一 error）。
