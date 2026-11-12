# v0.1.0 开发任务拆解（task-breakdown）

> 按 Step 列文件级改动，每步标注覆盖的 FR。架构依据见 [architecture.md](architecture.md)。顺序执行，Step 间有依赖；每步完成的定义 = 对应测试通过（见 [testing-strategy.md](testing-strategy.md)）。

## Step 0 项目骨架（FR：全部的前置）

- 建 `backend/`（FastAPI + SQLAlchemy 2 + MySQL 驱动）与 `frontend/`（Vite + React 18 + AntD）两个应用骨架；
- `backend/app/config.py`：DB 连接、`data/` 目录、LLM Provider（端点/key 环境变量/model）；
- `backend/app/models/`：按 architecture §4 建 ORM（Batch/Student/Submission/Grade/GradeRevision/ScoringContract/Roster/RosterStudent/BatchStat/llm_calls）+ Alembic 首版迁移；
- 依赖锁定 `requirements.txt`（坑 #21：锁定解释器，杜绝多 Python 漂移）；
- CORS、异常处理器、统一响应包装。
- **完成标志**：`uvicorn` 起服务、前端起 dev、迁移跑通、`GET /api/health` 通。

## Step 1 三材料上传（FR-01/02/03）

- `routers/uploads.py`：三端点（assignment/submissions/roster），格式校验（.docx/.pdf/.md/.txt / .zip / .xlsx）；
- `services/storage.py`：落盘 `data/uploads/{batch_id}/`，路径入库；
- 校验失败返回明确错误（缺哪列/支持哪些格式）（FR-01/03）；
- zip 解析规则配置入口（默认雨课堂正则，可自定义）（FR-02）。
- **FR-04 前置**：`routers/batches.py` 建批次时校验三材料齐备性（门闩逻辑）。

## Step 2 花名册解析与对账（FR-05/06/07）

- `engine/tools/roster.py`：openpyxl 读学号/姓名两列，缺列报具体列名（FR-03）；
- `services/reconciliation.py`：花名册 × 提交记录 → 已交/缺交（花名册唯一基准，FR-06）/名单外（FR-07）三分组；
- `routers/roster.py`：预览与对账查询端点（FR-05）。

## Step 3 引擎工具层（FR-14/15/18 + FR-10 判定部分）

- `engine/tools/parse_zip.py`：移植 skill `parse_submissions.py`——`fix_name`（cp437/utf-8/gbk/gb18030 三重编码修复）、`extract_top`（嵌套 zip、跳 .git/系统杂物）、`build_record`（尽力解析正则 `^(\d{9,12})-(.+?)(?:@|$)`，未命中→临时名+名单外标记）（FR-02；同生多份合并取正文最长+留痕 = FR-18）、`classify_urls`、`dedup`；子进程调用统一字节安全封装（坑）；
- `engine/tools/doc_status.py`：移植 skill `doc_status.py` 并按 architecture §3.3 拆层——`base_status()`（通用集）+ `category_status()`（品类注册表，编程类注册仓库判定）（FR-15）；`repo_check='不联网'` 模式显式传参（坑 #20：不用布尔）；
- `engine/tools/repo_check.py`：URL 清洗（classify_urls 移植）+ 不联网模式（存在即计）（FR-10）；联网检查留接口签名不实现；
- 单测覆盖：三异常文件名、判定边界（仅图片/内容极少/内容不相关/格式未解析）。

## Step 4 LLM 函数与契约合并（FR-08/09/10/16/17）

- `engine/llm/provider.py`：Pydantic AI `OpenAIChatModel` 接 GLM；模型/端点/key 走 config；调用留痕入 `llm_calls`；
- `engine/llm/keyword_extract.py`：作业要求文本 → 特征词候选（LLM 结构化输出）；
- `engine/llm/contract_merge.py`：表单+其他要求 → `merged_policy` + `dimension_overrides`（FR-09 确认页数据源）；
- `engine/llm/image_understand.py`：vision 模型读图，输出图片内容描述（FR-16）；
- `engine/llm/scoring.py`：评分 agent——`output_type=ScoreResult`（score/score_basis/comment/base_only），prompt 内嵌 `merged_policy` + 文档情况 + 图片描述；封顶规则（异常列表非空⇒score=base）在代码侧兜底，不信 LLM 自觉（FR-17）；
- `routers/contracts.py`：编辑/预览合并契约/确认门（`confirmed_by_teacher`）。

## Step 5 批改执行循环（FR-11/12/13）

- `engine/planner/fixed.py`：固定计划执行器——按 `parse_zip → doc_status → repo_check → [image_understand →] score` 顺序逐生执行；
- `services/grading_runner.py`：threading.Thread 包装；进度计数写库（done/total/current）；单生异常捕获标 `failed` 进复核、继续下一生（FR-12）；批次状态机（pending/running/done/interrupted）；
- `routers/batches.py`：`POST /{id}/start`（契约未确认 403）+ `GET /{id}/progress`；完成提示与结果页跳转数据（FR-13）。
- **完成标志**：40 份量级 zip 全程跑完，中途杀服务重启批次标 interrupted。

## Step 6 结果查看与改分（FR-19/20/21）

- `routers/results.py`：结果列表（含状态/异常标注/仅基础分标记，FR-19）、`PATCH /api/grades/{id}`（人工分/评语，写 GradeRevision 留痕，FR-20）、复核清单端点（FR-21）；
- 前端：结果页（表格+高亮+改分弹窗）、复核页、进度页（2s 轮询）。

## Step 7 导出与统计（FR-22/23）

- `engine/tools/build_excel.py`：移植 skill `build_xlsx.py` 三 Sheet 规范（明细黄底/缺交橙底/复核），成绩取人工分（有改分）否则机器分；
- `engine/tools/stats_report.py`：skill 第 9 步指标口径（提交/缺交/最高/最低/均分/分段/异常计数/待复核）（FR-23）；
- `routers/export.py`：xlsx 流式下载；`routers/stats.py`：统计 JSON；
- 前端：统计页（AntD 图表 + 指标卡）。

## Step 8 端到端验收（AC 全量）

- 按 [testing-strategy.md](testing-strategy.md) 跑全部 18 条 AC；41 份实测批次回归；
- 走 [release-checklist.md](release-checklist.md) 出 v0.1.0。

## 里程碑对照（ROADMAP v0.1.0 八项）

Step 1~2 = 上传+花名册 → Step 3~4 = 引擎+契约 → Step 5 = 后台批改 → Step 6 = 看分改分 → Step 7 = 导出统计 → Step 8 = 收口。
