# board — 当前态看板（覆盖式快照，2026-11-20）

> 整体重写、不追加历史。本文件 ≤100 行。历史看 pipeline.md 与 archive/。

## 项目一句话

由作业批改 skill 扩展的真实产品（兼容毕设）：上传式批量批改起步，逐步接入雨课堂与学情分析。毕设题目《基于多模态大模型与智能Agent的课程作业批改学情分析系统设计与实现》（导师林瑞，2026-11-06 系主任通过）。

## 当前阶段

**v0.1.1 已发布（tag `v0.1.1` → `050cef2`，2026-11-24 推 GitHub；262 passed；锚点 76/71/2/5）→ 进入 v0.2.0：ROADMAP 设计中**。注意：v0.1.1 tag 已落，后续补丁含用户可见行为变化须单建 `product/v0.1.2/` 增量目录（CONTRIBUTING 规则）。

## 角色分工（2026-11-12 用户定，长期）

| 角色 | 承担者 | 职责 |
|---|---|---|
| 项目经理 + 技术负责人 | **ZCode 主会话** | 论文全流程管理、需求对接与文档设计、代码审查（对照 FR/AC）、任务拆解与指派 |
| 开发实现 | **被指派的 agent**（Agent tool 子代理/其他会话） | 按卡写码，产出对照 AC 验收 |
| 决策者 | 用户（刘迪龙） | 拍板、验收、对外提交 |

铁律：主会话不亲手写开发代码；开发任务 = pipeline 建卡（带 AC）→ 指派 → 审查 → 回写状态。

## 里程碑

- [x] 需求挖掘 5 轮问答，19 条决策落档 decision-log（D-01~D-19a）
- [x] docs 四层体系 + memory 协作区 + AgentMemory 总库登记
- [x] product 三件套 v0.1.0（FR×23 / AC×18）+ development 五份（含 frontend-design）
- [x] 后端 Step 0~8 全量 + E2E 真批改 11 项全通（#373）
- [x] 前端六页全量 + 浏览器实测（#389，antd 5.29.3 + pro-components 2.8.10）
- [x] **v0.1.0 交付**：76 份真实批次 E2E（~20 分钟 0 失败）+ 用户实测驱动 7 张修补卡全验收 + 178 测试基线
- [x] **v0.1.0 发布**：打 tag `v0.1.0`、推送 GitHub（SSH 通道：HTTPS 443 被阻断）
- [x] **v0.1.1 文档落档**：product 增量（FR/AC-V011）+ development 五份 + 降耦清单（P-015）
- [x] v0.1.1 Step 9~11：判定精化三合一（P-016 / commit 1467d2d，215 passed）
- [x] v0.1.1 Step 12：降耦重构（P-017 / commit ca6434c，tests 零触碰 + 六页实测）
- [x] v0.1.1 Step 13：发布收口（.env.example / 根 README / downgrade 往返演练 / 同域 dist 托管 / Dockerfile+compose / 服务器部署验证后拆除）
- [x] v0.1.1 P-020 中间产物清理（parse 前 rmtree `_extracted` + 换格式清旧文件 + parse running 409 门）
- [x] v0.1.1 P-021 批改失败死态修复（对账 GET 只读 + savepoint 兜底 + failed 可重跑 + 失败原因透出，229 passed，决策 D-2026-11-23-26）
- [x] v0.1.1 P-022 复核清单站内预览（正文 + 内嵌图只读 Modal，240 passed；真库 10 图实测通过）
- [x] v0.1.1 P-023 未知 `/api/*` 路径返回 JSON 404（244 passed；真机 404 JSON / SPA 200 html 实测）
- [x] v0.1.1 P-024 结果页两表操作列统一（改分 → 预览 → 下载，列宽 180；tsc + build）
- [x] v0.1.1 P-025 20 人测试子集（`projectTest/test/20人子集/`，低分+边界+基本作业）
- [x] v0.1.1 P-026 契约确认页评分口径表格化（结构化 dimensions + 迁移 c7c265e5ed34，252 passed）
- [x] v0.1.1 P-027 确认勾选并入第 2 步（三步并两步，ZCode 亲修，tsc/HMR 验证）
- [x] v0.1.1 P-028 确认后自动跳批改发起页（ZCode 亲修，tsc/HMR 验证）
- [x] v0.1.1 P-029 批改信息完整性三合一（D-27 正确性>成本：正文全文/图结构化 urls/batch_id 落库，262 passed，批次 28 重跑马林峰 96 分回灌实证）
- [x] v0.1.1 发布：打 tag `v0.1.1` 推 GitHub（2026-11-24，050cef2）——P-019 锚点反填已由批次 27 完成，本卡就此收官
- [x] v0.1.1 L4 锚点实测反填（批次 27 全量真 LLM 重批：解析 76 / 有 URL 71 / 封顶 2 / 复核 5，均分 86.9）
- [x] v0.1.1 Step 14：76 份锚点反填（已由批次 27 全量重批实测完成）+ 打 tag `v0.1.1`（2026-11-24 已打已推）
- [ ] v0.2.0：ROADMAP 设计（进行中）→ 文档落档 → 拆卡实施
- [ ] 用户提交任务书（材料已备）
- [ ] 开题报告（academic/ 下一步，从 PRD + 文献提炼）

## v0.1.1 六项方向（ROADMAP 定稿）

1. docx 内嵌图提取走 vision（马林峰 10 张截图含仓库地址）
2. 判定细分「有报告·无仓库地址」+ **判定态与封顶态解耦**（`is_capped` 第三态）
3. `.doc` 老格式解析（antiword → soffice 两级）
4. 公共组件降耦（前端 6 项 / 后端 5 项 / 明确不做 9 项）
5. 发布收口（v0.1.0 六项欠账）
6. 回归锚点更新（41 份 → 76 份双栏）

## 下一步

1. v0.2.0 ROADMAP 设计：候选方向 = 雨课堂对接（扫码登录/名单拉取）/ 学情分析深化（毕设题目后半句）/ 个案 AI 深度复核（P-030 提议）/ 联网核查仓库 / 并发批改——待用户拍板范围后落 ROADMAP.md。
2. 任务书提交 + 开题报告（可指派 agent 初稿，负责人审）。
3. 服务器择期上线（产物已备：`docker compose up -d --build`；先迁 `data/uploads/26` 的 46MB 文件 + 安全组放行端口）。

## 环境与约束（速查）

- MySQL：`mysql+pymysql://grading:***@47.112.114.139:3306/grading_v01`（root 另备）
- LLM：Ark 端点 + `LLM_DISABLE_THINKING=true`（D-19a：思考链吃满 token 致 JSON 截断）
- uvicorn **必须 `--workers 1`**（进程内 `_ACTIVE` 防双开 + daemon 线程）
- 零鉴权 + CORS `*` **仅限内网**
- `projectTest/` 2.3G 老师真实数据，**不动**
- TodoTimer 权威 = WPF Debug 版 `panel` 子命令（`--tag 毕业设计`）
