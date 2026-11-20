# v0.1.1 架构增量（architecture delta）

> 本文件只写 v0.1.1 相对 [../v0.1.0/architecture.md](../v0.1.0/architecture.md) 的变更。分层架构、双模式编排、7 工具签名、数据模型、REST 概览、目录布局均沿用 v0.1.0，不重抄。用户契约见 [../../product/v0.1.1/delta-v0.1.1.md](../../product/v0.1.1/delta-v0.1.1.md)（FR-V011-01~03）。

## 0. 变更总览

| # | 变更 | 触及模块 | 对应 FR |
|---|---|---|---|
| §1 | 编程类判定新增「有报告·无仓库地址」档 | `engine/tools/doc_status.py` | FR-V011-02 |
| §2 | **判定态与封顶态解耦**（引入第三态「复核提示」） | `doc_status.py` · `planner/fixed.py` · `engine/llm/scoring.py` | FR-V011-02 |
| §3 | docx 内嵌图提取落盘并走 vision | `engine/tools/parse_zip.py` · `planner/fixed.py` | FR-V011-01 |
| §4 | `.doc` 老格式转换解析 | `engine/tools/parse_zip.py` | FR-V011-03 |
| §5 | 公共组件分层约定（降耦） | `frontend/src/**` · `backend/app/**` | 无（内部实现） |

---

## 1. 判定分层变更（FR-V011-02）

v0.1.0 的 `_code_category_status` 在 `不联网` 模式下是三分支（`doc_status.py:176-181`）：

```text
有仓库 URL      → 报告+仓库(未核验)   [正常]
无 repo 有 homepage → 有报告·仅主页      [非正常]
两者皆无        → 有报告·无仓库        [非正常 → 封顶]
```

v0.1.1 把最后一支**再按报告完整度拆两档**：

```text
两者皆无 + 报告正文实质充分 → 有报告·无仓库地址   [非正常但**不封顶**，进复核]
两者皆无 + 正文极少/未写报告 → 有报告·无仓库      [非正常且封顶]
```

判别依据：复用既有篇幅档位函数 `length_tier()`（`doc_status.py:61-73`，返回 充实/中等/简短/空）作为**唯一阈值来源**，不新增散落魔法数。判定实现落在 `_code_category_status` 内，签名增加当前正文的实质长度入参（由 `doc_status()` 组合入口从 `strip_to_body(text)` 的中文字符数传入）。

**分档边界（写入实现前的确定性约定，L1 测试据此断言）**：

| 正文中文实质字数（`strip_to_body` 去 URL/HTML/空白后） | 判定 |
|---|---|
| ≥ 800（`length_tier` ∈ {中等, 充实}） | 有报告·无仓库地址 |
| < 800（∈ {简短, 空}） | 有报告·无仓库 |

> 800 是既有档位边界（`length_tier` 的「中等」下界），沿用而非新造——论文里这是可解释的「中等篇幅以上视为报告成立」的口径。若实施中发现该阈值需调，只改 `length_tier` 一处，判定语义自动跟随。

通用集（正常/仅图片/内容极少/内容不相关/格式未解析）**不受影响**（FR-V010-15 的通用集口径继续有效）。

---

## 2. 判定态与封顶态解耦（FR-V011-02 的实现关键）

v0.1.0 现状存在一个隐含等式：**非正常态 = 封顶**。证据链：

- `planner/fixed.py:369` `normal = is_normal(status_raw, mode)`
- `planner/fixed.py:384` `status_arg = "normal" if normal else status_raw`
- `engine/llm/scoring.py:122-125`
  ```python
  is_normal = status == "normal"
  if not is_normal:
      score = base_score
      base_only = True
  ```
即：判定「异常」与「封顶」是同一个布尔。新增的「有报告·无仓库地址」要求**异常（进复核清单）但不封顶**，因此必须拆成两个正交标志：

| 标志 | 含义 | 决定什么 |
|---|---|---|
| `normal`（判定态） | 该判定是否算「正常态」 | 是否写 `abnormal_notes`、是否进复核清单 |
| `capped`（封顶态） | 该判定是否触发基础分封顶 | `score_one` 是否强制 `score=base_score, base_only=True` |

引入第三态后三种组合：

| 场景 | normal | capped | 表现 |
|---|---|---|---|
| 报告+仓库(未核验) / 有报告 | True | False | 正常打分，不进复核 |
| **有报告·无仓库地址**（新） | **False** | **False** | 正常打分（可高于基础分），但进复核清单提示老师核对 |
| 内容极少 / 仅图片 / 格式未解析 / 内容不相关 / 仅仓库URL / 仅主页 / 有报告·无仓库 | False | True | 封顶基础分 + 异常标注（v0.1.0 行为不变） |

**实现落点（3 处协同改）**：

1. `doc_status.py` 新增 `is_capped(status, mode) -> bool`——与 `is_normal()` 并列的第二个谓词，内部分档集合 `CAPPED_NC = NORMAL_NC - {'有报告·无仓库地址'}`（即「所有非正常态里，除了新增这一档以外都封顶」）。**`is_normal()` 语义不变**（避免波及 review/statistics 既有口径）。
2. `planner/fixed.py` 单生循环（`:369-385`）新增 `capped = is_capped(status_raw, mode)`，把 `score_one` 的最后入参从「复用的 status 字符串」改为显式 `capped: bool`（`status_arg` 继续传判定原文，供 prompt 使用）。
3. `engine/llm/scoring.py:122` 的 `is_normal = status == "normal"` 改为读 `capped` 参数；`base_only` 语义不变（`True` ⇔ 封顶）。

`_abnormal_notes`（`planner/fixed.py:234-241`）不改：它按 `normal` 决定是否写「文档判定:xxx」，`normal=False` 即自动进复核清单——与 FR-V011-02「提示老师核对」一致。`services/review.py` 的复核口径（`need_review` = failed 或 notes 非空）不变，自动承接。

> 设计取舍：另建一套「判定列表 → 是否封顶」的映射表也可以，但那会与 `is_normal` 产生第二套真值源（两处口径易漂移）。用一个显式谓词 `is_capped()` 表达「封顶集 = 非正常集 − {不封顶档}」，关系自解释且单源。

---

## 3. docx 内嵌图提取链路（FR-V011-01）

### 3.1 现状缺口

`parse_zip.build_record` 的 `.docx` 分支（`parse_zip.py:308-323`）只做正文抽取 + 超链接补录（`_extract_docx_links`）。Word 文档里的图片存在 `word/media/*` 包内条目中，**当前完全不落盘**——下游 `_image_paths`（`planner/fixed.py:102-111`）按解压目录里的扩展名筛图片，自然筛不到，vision 调用被跳过。实测后果：马林峰 10 张运行截图（其中含仓库地址）不被理解 → 判「无仓库」。

### 3.2 变更

`build_record` 的 `.docx` 分支在正文/链接处理后追加：

```text
_extract_docx_media(path, out_dir) -> list[str]
  从 docx zip 包读取 word/media/* 下的图片条目
  → 以「<docx basename>-media-<n><原扩展名>」为名落盘到 out_dir（即 _extracted/ 同目录）
  → 返回落盘绝对路径列表（供留痕/测试断言）
```

- **落盘位置**：`os.path.dirname(path)`（就是 `_extracted/` 解压目录），与独立图片文件同层——`_image_paths` 无需改逻辑即可筛到（这是本设计的收益点：**下游零改动**）。
- **命名冲突**：同生多份文档（如两份 docx）的 media 会撞名 → 前缀带 docx basename，天然去重；同 docx 内按条目序号递增。
- **嵌入 `file` 字段**：把落盘图片 basename 追加进该记录的 `file` 列表（`' | '` 连接口径与 `merge_records` 一致），使 `merge_records`（`parse_zip.py:361-405`）自然把图片 basename 带进合并记录的 `file` 字段——`_image_paths` 正是从 `rec.file` 拆 basename 定位。**不新增记录字段**。
- **失败容错**：media 提取任何异常（包结构异常/图片损坏）只跳过，不改 `parse_note`、不中断该生批改（沿用 parse_zip「尽力解析不中断」原则）。
- **图片大小护栏**：单图 >20MB 或单份文档 media 总量 >100MB 时跳过并留 `parse_note` 提示（防畸形文档把磁盘打满；上限常量集中定义，不散落）。

### 3.3 判定影响

图片被理解后，其描述文本 `image_desc` 已进入评分 prompt（`scoring.py:109`）。FR-V011-01 要求「图片里的地址也作判定依据」——实现上分两步：

1. **地址回灌**：`_extract_docx_media` 落盘后，若正文无任何 URL，则对 `image_desc` 文本再跑一次 `classify_urls`（复用 `parse_zip.classify_urls`，`repo_check.py` 同源），命中则把 URL 补进该记录的 `urls/url`——判定层自然看到仓库地址，走「报告+仓库(未核验)」。
2. 该步在 `planner/fixed.py` 的 **步骤 4 之后、步骤 5 之前**（`:375-384` 之间）执行：此时 `image_desc` 已生成，`status_raw` 已按正文判定。若回灌得到新 URL，需**重判一次 doc_status**（`_step` 记一次 `doc_status(rejudge)` 轨迹），避免「先判无仓库、后读到地址」的判定滞后。

> 取舍说明：为什么不在 `build_record` 里就读图？——`build_record` 是纯解析层（无 LLM 依赖，L1 确定性测试对象）；读图是 LLM 层职责。把「读图 → 回灌 URL → 重判」放在 planner 编排层，保持工具边界清晰（architecture v0.1.0 §3.2 的「工具签名即协议」不被打破）。

---

## 4. `.doc` 老格式解析（FR-V011-03）

`build_record` 的 else 兜底分支（`parse_zip.py:329-335`）对 `.doc` 走 `parse_markdown`（桩）→ 空文本 → `parse_note='格式:doc(markitdown无法解析,建议另存为docx)'` → 通用集判「格式未解析」封顶。

v0.1.1 新增 `.doc` 专门分支，**转换优先、失败兜底**：

```text
ext == '.doc':
    ① 试 antiword <path>            → 拿纯文本（本机路径 /mingw64/bin/antiword，已确认存在）
    ② 试 soffice --headless --convert-to docx --outdir <tmp> <path>
                                    → 转出 docx 后走既有 .docx 分支（含正文/超链接/内嵌图全套能力）
    ③ 两者都失败/都不可用           → 保留现有兜底：parse_note='格式:doc(无可用转换工具,请另存为docx)' + 封顶
```

- **探测与缓存**：转换工具可用性在模块加载时探测一次（`shutil.which('antiword')` / `which('soffice')`），结果模块级缓存——避免每份文档都跑一次 `which`。
- **优先 antiword**：纯文本路径最轻（无临时 docx 产物）；**soffice 作为增强路**：需要保留内嵌图时（FR-V011-01 与 FR-V011-03 的交叉场景——老格式文档里贴运行截图）只有转 docx 才能拿到 `word/media/*`，故 soffice 路优先于 antiword 的选择条件是「该文档需要走内嵌图链路」；实现取简化口径：**antiword 成功且能得到正文即用；antiword 不可用或失败才走 soffice**（内嵌图在老格式里属少数场景，先用文本保底，验收以 AC-V011-03 判据为准）。
- **超时**：转换子进程统一 60s 超时（防 soffice 卡死拖住整批），超时即走失败兜底。子进程调用沿用 v0.1.0 的字节安全封装（坑：GBK 环境编码）。
- **临时目录**：soffice 的 `--outdir` 指向该批次 `_extracted/` 下的临时子目录，转换成功后该 docx 留在原地参与后续解析（与独立 docx 提交同路径），批次删除时随目录清理。
- `.wps` / `.7z` / `.odt` 等维持 v0.1.0 兜底口径不变（FR-V010-14 继续有效）。

---

## 5. 公共组件分层约定（降耦，无 FR）

> 本节是 v0.1.1 第 6 项（代码审查 + 抽取公共组件）的定案约定，也是毕设论文「系统设计」章里「模块划分与低耦合设计」一节的素材源。逐项清单与验收见 [refactor-plan.md](refactor-plan.md)。

### 5.1 前端分层（`workspace/frontend/src/`）

| 层 | 目录 | 职责 | 禁令 |
|---|---|---|---|
| 基础请求 | `api/client.ts` | fetch 封装、`ApiError`、二进制下载 | 不承载业务语义、不拼业务 URL |
| **端点层（新增）** | `api/batches.ts` 等 | 每个后端端点一个强类型函数（`getBatch`/`getStats`/`getResults`/`startBatch`/`exportBatchXlsx`…） | 页面禁止手拼 `/api/...` 字符串 |
| **hooks（新增）** | `hooks/useBatchStatus.ts` · `hooks/usePolling.ts` | 跨页复用的状态逻辑（批次状态拉取、定时轮询启停） | hook 内不渲染、不弹 toast |
| **shared（新增）** | `shared/errorMessage.ts` · `shared/constants.ts` | `errText(err, fallback)` / `ErrorCode` 常量表 / `DEFAULT_PAGE_SIZE` | 不依赖 React |
| 组件 | `components/` | 跨页展示组件（`StepBar`、`PageState`） | 组件不自己发请求 |
| 页面 | `pages/` | 组装：取数（经端点层）→ 渲染 → 交互 | 页面不直接 fetch、不重复实现错误文案 |

要点：
- **`ApiError` 必须被页面层用起来**：v0.1.0 的错误码判断走 `err as Error & { code?: string }` 逃逸断言（`ProgressPage.tsx:150`），编译期无保护；v0.1.1 统一为 `isApiErrorCode(err, ErrorCode.X)`，错误码集中在 `shared/constants.ts`。
- **同一语义只留一个 `useEffect`**：`GET /api/batches/{id}` 取 status 的三页重复（`ContractPage.tsx:99-110` / `ResultsPage.tsx:78-89` / `StatsPage.tsx:28-39`）收敛到 `useBatchStatus`；`ProgressPage` 例外——它用轮询响应里的 `status`（更新鲜），不改为 hook（见 refactor-plan §C）。

### 5.2 后端分层（`workspace/backend/app/`）

| 模块（新增） | 职责 | 替代的散落点 |
|---|---|---|
| `app/repo.py` | `get_batch_or_404(db, id)` / `get_grade_or_404(db, id)` / `get_roster_or_404` | `routers/batches.py:54` 与 `routers/contracts.py:56` 两份同名函数；`uploads.py:43,125`、`export.py:32` 手写同款 |
| `app/constants.py` | `BatchStatus`（pending/running/done/interrupted/failed）、`GradeStatus`、`SCORE_MIN/MAX`、`BASE_SCORE_DEFAULT` | `"running"` 字面量 6 处；`SCORE_MIN, SCORE_MAX` 在 `results.py:34`；Grade 状态在 `review.py:20-21`（保留 re-export 兼容） |
| `app/services/file_response.py` | `attachment_response(path, ascii_fallback, media_type?)`——RFC 5987 `filename*=UTF-8''…` 单源 | `routers/export.py:44-48` 与 `routers/results.py:216-219` 两份逐字相同构造 |
| `services/storage.py` 内部 | `_data_root()` 单函数承载「相对 data_dir 锚定 backend/」 | `storage.py:55,121,130` 三处重复的三层 `parent` 推导 |

约束：
- **repo 层只做「取或 404」，不做业务规则**（如 running 禁删属路由/服务层判断）——避免把状态机塞进 DAO 变成隐形耦合。
- **`constants.py` 只放跨模块共享的枚举与边界值**，单模块内用的局部常量仍留在原文件（防「常量垃圾场」）。
- 路由层不直接 import 引擎内部实现这条 v0.1.0 约束**保持不变**（唯一的既有违反点 `batches.py:22` 的 `parse_and_persist` 属设计取舍，本期不动）。

### 5.3 降耦的验收纪律

纯重构，**行为零变更**：

1. 既有测试断言**不得修改**（允许新增用例，禁止放宽/删除既有断言）——某断言因重构失败 = 引入了行为变更，必须回退实现而不是改测试；
2. `178 passed` 基线保持全绿（v0.1.1 新增 L1 用例后总数上升，但原 178 必须仍在其中且不降级）；
3. 前端 `tsc --noEmit` + `vite build` 通过；
4. 六个页面浏览器实测逐页走一遍（不靠单测覆盖交互）。
