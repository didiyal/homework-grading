# v0.1.0 架构设计（architecture）

> 本文 = 技术实现权威 + 毕设论文「系统设计与实现」章节素材源。用户契约见 [../../product/v0.1.0/functional-requirements.md](../../product/v0.1.0/functional-requirements.md)（FR-NN），决策依据见 [../../decision-log.md](../../decision-log.md)（D-13/D-16/D-17）。

## 1. 技术栈总览

| 层 | 选型 | 说明 |
|---|---|---|
| 前端 | React 18 + Vite + Ant Design | 管理后台型界面，进度/表格/表单组件现成 |
| 后端 | Python 3.11+ / FastAPI | 与批改引擎同进程，无跨语言边界 |
| Agent 底座 | **Pydantic AI** | agent 循环 + 工具注册 + 结构化输出；v0.1 用其工具层，编排自写 |
| LLM | GLM（内置 key，OpenAI 兼容端点） | 经 Pydantic AI 模型中立接口接入；多模态模型读图 |
| 数据库 | MySQL 8（用户自有服务器）+ SQLAlchemy 2.x | 接入前盘点清理服务器（P-003） |
| 文件存储 | 本地磁盘（`data/uploads/`、`data/outputs/`） | 路径入库，文件不进库 |
| Excel | openpyxl | 三 Sheet 输出（skill 同款） |
| 文档解析 | markitdown + python-docx/PyMuPDF | docx/pdf/md/txt → 文本 |

## 2. 分层架构

```text
┌──────────────────────────────────────────────────────┐
│ 前端 React+AntD                                        │
│  上传页 │ 契约配置页 │ 批改进度页 │ 结果改分页 │ 统计页     │
└───────────────▲──────────────────────────────────────┘
                │ REST (JSON) + 轮询 GET /batches/{id}/progress
┌───────────────┴──────────────────────────────────────┐
│ FastAPI 服务层  routers/                               │
│  batches │ uploads │ roster │ contract │ results │ export│
├──────────────────────────────────────────────────────┤
│ 应用服务层  services/                                   │
│  BatchService（批次状态机）  GradingRunner（后台线程编排）  │
├──────────────────────────────────────────────────────┤
│ 批改引擎  engine/                                       │
│  planner（固定计划执行器）  tools/（7 工具）  llm/（2 函数） │
├──────────────────────────────────────────────────────┤
│ 数据层  models/（SQLAlchemy）  data/（本地文件）           │
└──────────────────────────────────────────────────────┘
```

## 3. 批改引擎设计（核心，支撑论文「智能Agent」）

### 3.1 双模式编排（决策 D-13）

引擎 = **编排器 + 工具层**，两种计划模式共用同一工具层：

- **v0.1 固定计划（planner.fixed）**：纯 Python 顺序执行器，按管线次序调工具——`parse_zip → doc_status → repo_check → [image_understand →] score → 汇总`。确定性执行，无 LLM 决策，稳定可复现（AC-08 的 40 份全程由它保证）。
- **v0.3 动态计划（planner.llm）**：同一 `tools/` 注册进 Pydantic AI agent，LLM 在循环中自主决定调用次序与轮次（自主仓库验证、深度分析）。工具签名即 agent 工具协议，**升级零重构**。

### 3.2 工具层（7 工具，签名即协议）

| 工具 | 签名要点 | 返回 | 复用来源（skill 脚本） |
|---|---|---|---|
| `parse_zip` | `(zip_path, id_regex?) -> list[SubmissionRecord]` | 每生 sid/name/text/ext/urls/parse_note；中文文件名修复、嵌套 zip、尽力解析（D-16） | parse_submissions.py：`fix_name`/`extract_top`/`build_record`/`dedup`/`classify_urls`/`run_signals` |
| `doc_status` | `(rec, text, repo_check, topic_kws) -> status` | 通用集判定 + 品类追加判定（§3.3） | doc_status.py：`doc_status`/`length_tier`/`is_normal`（41 份批次验证，逻辑原样移植、接口分层改造） |
| `repo_check` | `(urls, mode='不联网') -> RepoInfo` | URL 存在即计「报告+仓库(未核验)」；模式显式枚举（坑 #20） | check_repos.py：`classify_urls` 清洗逻辑；联网检查留接口不实现 |
| `image_understand` | `(image_paths, context) -> str` | 多模态 LLM 读图描述（截图/流程图内容），单次调用 | parse_submissions.py：`setup_ocr` 思路；模型换 GLM-4V 级 |
| `score` | `(contract, record, status, image_desc) -> ScoreResult` | 结构化输出（score/score_basis/comment/base_only），`output_type=ScoreResult` 保证 JSON 合规；封顶规则代码侧兜底 | skill 第 7 步规则（宽松/适中/严格语义）固化进 prompt 模板 |
| `build_excel` | `(batch_id, scores, roster) -> xlsx` | 三 Sheet（明细/缺交/复核），人工改分保留 | build_xlsx.py：Sheet 结构与高亮规范 |
| `stats_report` | `(batch_id) -> StatsReport` | 提交/缺交/最高最低均分/分段/异常计数/待复核 | skill 第 9 步指标口径 |

### 3.3 判定分层机制（FR-15，决策 D-16）

```text
判定 = 通用判定集（所有品类）        + 品类追加判定（按 contract.assignment_type 注册）
       正常│仅图片│内容极少│            编程类：仅仓库URL│有报告·无仓库│有报告·仅主页
       内容不相关│格式未解析            （后续品类在此注册专属判定，通用集不动）
```

实现：`doc_status` 工具内拆为 `base_status()`（通用）与 `category_status()`（品类注册表，dict 按品类查）；封顶规则统一——异常列表非空 ⇒ score=基础分。

### 3.4 评分契约数据模型（FR-08/09）

```text
ScoringContract {
  assignment_type: 报告类|编程类        # 决定品类追加判定与 repo_check 模式
  severity: 宽松|适中|严格             # 加分语义三档
  base_score: int (0-100, 默认60)
  topic_keywords: list[str]           # 特征词，自动提取候选+人工增删
  extra_requirements: str?            # 自由文本「其他要求」
  merged_policy: str                  # 合并后完整契约文本（LLM 可读）
  dimension_overrides: list[DimensionChange]?  # 其他要求引发的维度调整（FR-09 确认页展示）
  confirmed_by_teacher: bool          # 二次确认门（未确认不可开批）
}
```

合并流程：表单+其他要求 → LLM 生成 `merged_policy` 与 `dimension_overrides`（哪些维度加权/降权/新增）→ 前端契约确认页整体展示 → 老师确认 → `confirmed_by_teacher=true` 才允许开始批改。

### 3.5 人审点（3 类轻量挂起，用户口径「有但不多」）

| 人审点 | 层 | 实现机制 |
|---|---|---|
| ①契约二次确认（批前） | 产品流程层 | 确认页 + `confirmed_by_teacher` 门闩，非引擎挂起 |
| ②批后改分/复核（批后） | CRUD 层 | 改分留痕表，无引擎交互 |
| ③自主操作授权（v0.3） | 引擎内真挂起 | Pydantic AI deferred tools：工具执行前暂停→老师批准→恢复；单点挂起，不需要整图 checkpoint |

### 3.6 并发模型（FR-11/12）

- **后台线程**：`GradingRunner` 以 `threading.Thread` 启动一批次，逐生执行固定计划；每生完成即写库并推进进度计数。
- **前端轮询**：`GET /api/batches/{id}/progress` 返回 `{done, total, current_student, failures[]}`，前端 2s 轮询；服务重启后批次状态标 `interrupted`，可重新发起。
- **失败隔离**：单生异常捕获 → 该生标 `failed` 记错误信息进复核清单 → 继续下一生（AC-09）。
- **LLM 调用**：串行逐生（一期不并发，避免限流）；升级位 = v0.3 换 asyncio + 信号量并发，或任务队列。

## 4. 数据模型（ER 概要）

```text
Batch 批次 ─┬─ 1:N Student 学生 ── 1:N Submission 提交（文件路径/解析记录/parse_note）
            │                    └─ 1:1 Grade 评分（机器分/依据/评语/状态/异常标注/判定义）
            ├─ 1:1 ScoringContract 契约（确认门/维度调整）
            ├─ 1:N GradeRevision 改分留痕（原机器分/人工分/改者/时间）
            └─ 1:1 BatchStat 统计快照
Roster 花名册 ── 1:N RosterStudent（缺交对账基准）
```

关键约束：Grade 唯一（批次×学生）；人工改分不覆盖机器分（GradeRevision 追加）；文件路径存库、文件本体在磁盘。

## 5. REST API 概览

| 方法/路径 | 作用 | 对应 FR |
|---|---|---|
| POST /api/uploads/assignment / submissions / roster | 三材料上传 | FR-01~03 |
| POST /api/batches | 建批次（材料齐备校验，FR-04 门） | FR-04 |
| GET /api/rosters/{id}/reconciliation | 已交/缺交/名单外对账 | FR-05~07 |
| PUT /api/contracts/{id} · POST /api/contracts/{id}/confirm | 契约编辑与二次确认 | FR-08~10 |
| POST /api/batches/{id}/start · GET .../progress | 发起批改 / 进度轮询 | FR-11~13 |
| GET /api/batches/{id}/results · PATCH /api/grades/{id} | 结果查看 / 人工改分 | FR-19~21 |
| GET /api/batches/{id}/export.xlsx · /stats | 三 Sheet 导出 / 统计 | FR-22~23 |

## 6. LLM Provider 配置（FR，D-11-11-14）

- 配置集中 `config.py`：`LLM_PROVIDER=glm`，端点/key/model 三项（key 内置不入库、走环境变量注入服务器）；
- 经 Pydantic AI `OpenAIChatModel(base_url=...)` 接 GLM；换供应商=改配置不改代码（模型中立接口即 Provider 抽象）；
- 多模态读图用同厂商 vision 模型；调用留痕（请求摘要/耗时/token）入 `llm_calls` 表，供论文实验数据与复核。

## 7. 仓库布局（规划）

```text
backend/
  app/main.py  config.py
  routers/  services/  models/  engine/{planner,tools,llm}
  tests/{unit,integration}
frontend/          # React+AntD（Vite）
data/{uploads,outputs}
docs/  memory/
```
