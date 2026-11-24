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

判别依据：复用既有篇幅档位函数 `length_tier()`（`doc_status.py:61-73`，返回 充实/中等/简短/空）作为**唯一阈值来源**，不新增散落魔法数。判定实现落在 `_code_category_status` 内，签名增加当前记录正文长度入参（由 `doc_status()` 组合入口传入 `rec['text_len']`）。

**分档边界（写入实现前的确定性约定，L1 测试据此断言）**：

| 正文原始长度 `text_len`（含 URL/HTML 噪声，与 `length_tier` 同口径） | `length_tier` 结果 | 判定 |
|---|---|---|
| ≥ 800 | 中等 / 充实 | 有报告·无仓库地址（**不封顶**） |
| < 800 | 简短 / 空 | 有报告·无仓库（封顶） |

> **口径必须是「原始长度」而不是「剥净后中文字符数」**（2026-11-20 实测校正）：
> 批次 26 四位「有报告·无仓库」学生的 `submissions.text_len` 分别是覃祯獒 **2823**、黄彦哲 **3952**、田小 **2292**、马林峰 **2253**——全部 ≥800。但覃祯獒剥掉 URL/空白/表格噪声后的**中文字符数只有 746**（该生正文含大量仓库地址行与表格残留）。若改用「中文字符数 ≥800」判据，覃祯獒会被继续封顶 60 分，与「报告完整、仅漏写地址」的实际判断相反。
> `length_tier` 的 docstring 本来就写「按原文长度，含 URL/HTML 噪声」，本版沿用该既定口径，不新造第二套长度度量。
> 800 是既有档位边界（`length_tier` 的「中等」下界），沿用而非新造——论文里这是可解释的「中等篇幅以上视为报告成立」的口径。若实施中发现该阈值需调，只改 `length_tier` 一处，判定语义自动跟随。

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
- **实现落点（实施后补记）**：`parse_zip.py:169-227` 的 `_extract_docx_media`，护栏常量在 `:186-192`；跳过的条目累计计数并写进 `parse_note` 留痕（不静默丢弃）。

### 3.3 判定影响

图片被理解后，其描述文本 `image_desc` 已进入评分 prompt（`scoring.py:109`）。FR-V011-01 要求「图片里的地址也作判定依据」——实现上分两步：

1. **地址回灌**：`_extract_docx_media` 落盘后，若正文无任何 URL，则对 `image_desc` 文本再跑一次 `classify_urls`（复用 `parse_zip.classify_urls`，`repo_check.py` 同源），命中则把 URL 补进该记录的 `urls/url`——判定层自然看到仓库地址，走「报告+仓库(未核验)」。
2. 该步在 `planner/fixed.py` 的 **步骤 4 之后、步骤 5 之前**（`:375-384` 之间）执行：此时 `image_desc` 已生成，`status_raw` 已按正文判定。若回灌得到新 URL，需**重判一次 doc_status**（`_step` 记一次 `doc_status(rejudge=True)` 轨迹），避免「先判无仓库、后读到地址」的判定滞后。

**重判的三重条件**（缺一不可，实施后确定）——因为 `test_planner.py` 的轨迹断言是按步名**精确等值**的，无条件重判会让既有断言全红：

1. `image_desc` 非空（确实读了图）；
2. `rec_dict['urls']` 为空（正文当前无任何 URL，否则无需回灌）；
3. 从 `image_desc` 命中 gitee/github 仓库或主页地址（确实回灌出了新 URL）。

三条同时满足才补 `urls/url/homepages/homepage` 并重判。实测三种分支都有对应用例覆盖（`test_planner.py:274` 命中 / `:308` 正文已有 URL / `:329` 描述无 URL）。

> 取舍说明：为什么不在 `build_record` 里就读图？——`build_record` 是纯解析层（无 LLM 依赖，L1 确定性测试对象）；读图是 LLM 层职责。把「读图 → 回灌 URL → 重判」放在 planner 编排层，保持工具边界清晰（architecture v0.1.0 §3.2 的「工具签名即协议」不被打破）。

### 3.4 评分信息完整性与回灌强化（P-029，D-2026-11-23-27「正确性优先于成本」）

批次 28 实测暴露上节机制的脆弱点：马林峰 10 张截图的仓库地址**回灌失败**（判「有报告·无仓库地址」88 分，批次 27 同文件成功纯属运气）。归因两层：①vision 转述 `max_tokens=600`，10 图预算不够，排后的图描述截断、完整 URL 没写进转述文本 → 条件③正则扑空；②评分模型只看正文前 1200 字摘要，信息量不足。用户拍板「批改正确性 > 成本」，三项变更：

1. **评分正文摘要取全文**：`planner._record_to_dict` 新增 `text_full`（= `rec.text` 解析全文），`scoring._summarize_run_signals` 优先取 `text_full`（上限 8000 字防病态长文，≥用户要求的 5000+）；无 `text_full` 的旧调用回退 `text` 行为不变。**判定分档口径不动**（仍按 D-2026-11-20-20 的原始 `text_len`）。
2. **图理解结构化输出**：`ImageUnderstanding(description + urls)`（prompt 强制「图中全部 URL 逐字原样回填，含截图里显示的仓库地址」），`max_tokens` 600 → 1500；**返回值保持 str**（description + 「图中链接: <url>」清单行拼接），§3.3 的回灌三重条件与 `URL_RE` 正则零改动，命中可靠性由结构化字段保证而非转述措辞。
3. **`llm_calls.batch_id` 落库**：`call_llm` 的 `batch_id` 形参此前**无任何调用方传值**（447 条全 NULL，留痕无法归组）；P-029 把 `score_one / understand_images / merge_contract` 全部串上批次 id（`keyword_extract` 全仓无生产调用方，不串）。新形参默认 None，既有调用行为不变。

实测验收（批次 28 全量重跑）：马林峰 **88 → 96**，判定转「报告+仓库(未核验)」退出复核清单；其余 5 行判定不回退（覃祯獒/黄彦哲/田小「有报告·无仓库地址」、李旺旺/王星月「仅主页」封顶 60）；`llm_calls` 出现 batch_id=28 共 26 行（20 score + 6 image_understand）。测试 262 passed（+10）。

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

#### 4.1 实施后补记：两道前置门（实测驱动，原设计未含）

实施阶段用真实素材验证时发现两个必须补的防护，**已落地**，此处记录以免文档与实现脱节：

**① OLE2 签名门（`_is_doc_ole2`）——防 soffice 假成功**

原设计假定「转换失败即走兜底」。实测推翻了这个假设：`soffice` 对**任意字节**都能报「转换成功」，并把原始字节当正文吐出——用 `b"fake doc bytes"` 验证时得到 `text='fake doc bytes'`、`parse_note` 为空。若不加门，AC-V011-03 的「损坏 doc 应回退格式未解析」判据**直接失效**（损坏文件会被当成合法报告打分）。

现行规则：进入转换前先查文件签名——既非 OOXML（`PK\x03\x04`）也非 OLE2（`D0CF11E0...`）→ 直接落兜底文案，**不调外部工具**。这同时避免了无谓的子进程开销。

**② 改名 docx 嗅探（`_is_docx_zip`）——学生把 docx 存成 .doc**

实测李海琦那份 226KB `.doc` 的文件头是 `PK\x03\x04` + 包内含 `word/document.xml`——**它其实是 docx，只是扩展名写成了 `.doc`**。antiword 对这类文件会报「is not a Word Document」，原设计（antiword→soffice）虽能在本机蒙对（LibreOffice 能识别），但多绕一层且强依赖 LibreOffice 安装。

现行规则：`.doc` 分支第 0 步先嗅探是否为 docx zip，是则直接走 python-docx 主路。收益：该生**额外拿到了 4 张内嵌图**（原设计只有 soffice 路才有 media），且不依赖外部工具。

> 这两条印证了一条经验：**外部转换工具的「成功」不可信**——子进程返回码为 0 不等于产物合法，必须校验产物形态。已作为坑记入 `memory/pitfalls.md`。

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

### 5.4 接口层两条硬约束（P-021 实测事故驱动）

> 批次 27「点开始批改即整批 failed」的复盘：进度页一进页面就 `GET /reconciliation`，而该 GET 会补/刷 `Student` 行并 commit；批改线程 `parse_and_persist` 同时在逐生 INSERT，且整轮解析只 commit 一次（长事务）。MySQL InnoDB 默认 REPEATABLE READ ⇒ 批改线程的事务快照看不见对账请求并发提交的新行 ⇒ 判定「不存在」→ INSERT → 撞 `uq_student_batch_sid` ⇒ 整批 failed。决策见 [../../decision-log.md](../../decision-log.md) D-2026-11-23-26。

| 约束 | 内容 | 落地 |
|---|---|---|
| **GET 一律只读** | 任何 `GET` 端点不得产生 INSERT/UPDATE/DELETE。查询型接口的「顺手落库」是并发事故源：它与后台线程的长事务共享唯一键，而 RR 快照让写者互相看不见 | 对账拆两层：`compute_reconciliation`（纯读，GET 专用）+ `persist_reconciliation`（写，仅 `parse_and_persist` 末尾调用）；`GET /api/rosters/{id}` 同步改只读 |
| **终态必须可自救** | 任何批次终态（done / interrupted / failed）都必须存在一条不改数据的自救路径（重跑 / 重解析 / 重传），且失败原因必须返回给用户——否则是「死态」而非终态 | `BatchStatus.STARTABLE` 含 `FAILED`；`GET /progress` 返回 `snapshot['error']`；前端 failed 态 Alert 展示原因 + 按钮转「重新批改（全量重跑）」 |

并发写兜底（纵深防御）：`parse_and_persist` 的 `Student` INSERT 包 `begin_nested()` 保存点，撞同键 `IntegrityError` 时回滚保存点 → `SELECT ... FOR UPDATE`（MySQL 当前读，绕过 RR 快照）复用已有行；**只**捕获同键冲突，其余异常保持批次级失败语义。

---

## 6. 部署形态（v0.1.1 发布收口新增）

> 本节对应 [release-checklist.md](release-checklist.md) A/E 节；决策依据见 [../../decision-log.md](../../decision-log.md) D-2026-11-23-24。

### 6.1 单镜像同域托管（默认形态）

一个 Python 容器同时承载 **API** 与**前端 dist**，同域、免 CORS、免反向代理：

```text
浏览器 ──► :8000 ──► FastAPI
                      ├─ /api/*         → 路由器（routers/）
                      ├─ /assets/*      → StaticFiles(static/assets)
                      └─ 其余路径        → SPA 回落 static/index.html
```

实现：`app/main.py` 末尾按 `backend/static/` 是否存在条件注册——目录不存在（开发态）自动跳过，不影响 API，也无需在测试里构造静态资源。

**SPA 回落的必要条件**：该 catch-all 路由必须**最后注册**（FastAPI 按注册顺序匹配，此前所有 `/api` 路由优先命中）。**P-023 已修复**：catch-all 内先判断路径是否以 `/api/` 开头，是则直接返回统一 JSON 404（`{"ok": false, "code": "not_found", ...}`）而非 index.html——旧行为会让前端 `client.ts` 收到 200 HTML 后报「响应格式异常（缺少 ok:true）」，把旧进程/路由拼错伪装成前端故障；非 `/api` 路径仍回落 index.html。

**路径穿越防护**：回落前校验 `resolve()` 后仍在 static 目录内。

### 6.2 镜像与构建

| 项 | 取值 | 理由 |
|---|---|---|
| 基础镜像 | `python:3.11-slim` | 项目要求 3.10+；服务器默认只有 Python 3.6.8，必须容器化 |
| 运行用户 | `uid 1000`（非 root） | 沙箱化底线 |
| **data 目录预建** | 镜像内 `mkdir -p /app/data/{uploads,outputs}` + `chown` | **命名卷首次创建时继承挂载点的属主**；若挂载点不存在，卷由 root 建出，非 root 进程 `PermissionError`（实测踩坑） |
| `.doc` 工具 | `antiword`（必装，~2MB） | 真 OLE2 `.doc` 的主路径 |
| LibreOffice | `ARG WITH_LIBREOFFICE=false` 可选 | 完整 office 约 +1.2GB；只有需要「保留 .doc 内嵌图」的 soffice 路才需要 |
| 包源 | apt/pip 均走 `mirrors.aliyun.com` | 实测 `deb.debian.org` 38KB/s vs 阿里云 11.7MB/s（差 300 倍），国内机器不换源构建会卡死 |
| 镜像体积 | 384MB（不带 office） | |
| 启动命令 | `uvicorn --workers 1` | 硬约束：进程内 `_ACTIVE` 防双开 + daemon 线程模型 |

### 6.3 网络与端口

- 容器 `8000:8000`；`extra_hosts: host.docker.internal:host-gateway` 供容器内访问宿主机 MySQL。
- 宿主机若已有站点占用 80/443，保持不动，直接用 `:8000` 访问（不改既有 nginx 站点，风险最低）。
- 需要域名/HTTPS 时再加独立 nginx server 块反代到 8000（`client_max_body_size 210m`、`proxy_read_timeout 300s`——契约合并 LLM 调用最长 180s）。
- **云服务器需另开放安全组端口**：阿里云安全组独立于 iptables，实测服务器自访问公网 IP:8000 也不通即为安全组拦截。

### 6.4 与测试的关系

静态托管是**条件注册**，测试环境无 `static/` 目录 ⇒ 不注册 catch-all ⇒ 既有 `215 passed` 一条不受影响（已验证）。若要测同域托管本身，起服务后手工验四项：`/` → index.html、`/api/health` → JSON、`/batches/26/results` → 200 HTML、`/assets/*.js` → 200 JS。

---

## 7. 文件生命周期与清理策略（v0.1.1 P-020 新增）

> 背景：v0.1.0 的解压目录只写不清，且换格式重传会留孤儿文件。用户实测追问「中间产物到底什么时候清」，梳理后发现清理路径只有「删材料 / 删批次」两条，其余场景（重批多轮、换格式重传、隔天导出）产生的文件在删批次前无法回收。

### 7.1 三层目录与清理归属

```text
data/
  uploads/{batch_id}/
    assignment.{ext} / submissions.zip / roster.xlsx   ← 三材料原件
    _extracted/                                        ← 解析中间产物
      {学号}-{姓名}@…#{原名}.docx                        ← 解压出的学生文件
      …-media-{n}.png                                  ← docx 内嵌图（FR-V011-01）
      …_unz/                                           ← 嵌套 zip 再解压目录
  outputs/{batch_id}/批改明细-{批次名}-{YYYY-MM-DD}.xlsx ← 导出件
```

| 产物 | 删单个材料 | 「重新批改」 | 删批次 |
|---|---|---|---|
| 三材料原件 | ✅ 删哪个清哪个 | ❌ | ✅ |
| `_extracted/` | ✅ 仅删 `submissions` 时连带 `rmtree` | ✅ **解析前自动清空重建** | ✅ |
| `outputs/` 导出件 | ❌ 无单删端点 | ❌ | ✅ |

### 7.2 本版新增的三条规则

**① 每次解析前清空 `_extracted/` 重建**（`planner/fixed.py` 的 `parse_and_persist`）

`shutil.rmtree(work_dir, ignore_errors=True)` 放在调 `parse_zip` 之前。`parse_zip` 内部自行 `makedirs`，无需手动建目录。效果：重批、重复 parse 都从干净目录开始，不再叠加历史文件——实测批次 26 连续三次 parse 稳定在 **252 条目 / 45MB**（此前 91 条目是残缺目录，本轮为首次真正完整解压：76 份学生文件 + **176 张内嵌图**，后者分布在前 32 份文档）。

**失败语义取舍**：zip 损坏导致解析失败时，旧解压产物已被清掉。这是**有意为之**——旧产物对应旧提交包，zip 都坏了本就该判失败（批次标 failed），不存在「新解析失败还能继续用旧文件下载」的合理预期。替代方案（先解压到 `_extracted.tmp` 再原子替换）的代价是 Windows 上目录 rename 非原子 + 双份磁盘占用，不采用。

**② 换扩展名重传时清同 kind 旧文件**（`services/storage.py` 的 `save_upload`）

落盘名固定为 `{kind}{ext}`：同扩展名重传会覆盖（原有 unlink+rename），但**换扩展名**（`assignment.docx` → `assignment.pdf`）会生成新文件，旧文件不再被 DB 引用即成永久孤儿。新增：原子 rename **成功之后**，按 `{_FIXED_BASENAME[kind]}.*` 前缀精确匹配删除除刚写文件外的同 kind 旧文件（含历史崩溃残留的 `.tmp`）。顺序约束：落盘失败路径不得动旧材料。

**③ `POST /api/batches/{id}/parse` 补 running 409 门**（`routers/batches.py`）

本规则 ① 引入的 hazard：parse 会 `rmtree` 批改线程正在读取的解压产物，若批改进行中触发 parse，单生解析/读图路径会因文件消失而中断。故与材料删除端点同口径拒绝（409 `batch_already_running`，文案「禁止重新解析」）。状态门**放在材料门之前**，避免 running 时误报「缺少材料」。前端目前无任何调用此端点的位置（仅 API 可达），但 hazard 由本版改动引入，必须堵住。

### 7.3 仍然存在的限制（未做，列入已知问题）

- **导出件按日期累积**：`批改明细-{名}-{日期}.xlsx`，同日覆盖、隔天新增，且**无单删端点**——只能删批次回收。
- **无磁盘水位检查**：仅有单文件 200MB、media 单图 20MB / 单文档 100MB 护栏，没有「剩余空间不足则拒绝新批次」的保护。
- **无软删除/回收站**：删批次即物理删除（DB 级联 + 磁盘 `rmtree`），不可恢复。
- **单批次实测量级**：zip 22MB + 解压 45MB ≈ **67MB/批**（76 人规模），一学期 3 班 × 10 次作业 ≈ 2GB。

---

## 8. 契约确认页评分口径表格化（P-026 新增）

> 背景：老师实测反馈「作为老师我肯定更加关注评分口径」——v0.1.0 的第 2 步把 `merged_policy` 整段塞进 `Descriptions`，「维度调整」是一排语义不明的 Tag。

### 8.1 数据流（新增结构化维度）

```text
表单 + 其他要求 → merge_contract（LLM）
                    ├─ merged_policy      文字契约（≤200 字，scoring prompt 内嵌，**唯一输入不变**）
                    ├─ dimension_overrides 逐维度调整（新增/调整/维持 + 理由）
                    └─ dimensions         【新增】[{name, weight, criteria}]（权重和=100）
                                             ↓ 存 scoring_contracts.dimensions（JSON，可空）
GET/PUT /api/contracts/{id} → 前端第 2 步 → 维度表格 / 折叠全文
```

约束：
- **`merged_policy` 仍是评分 prompt 的唯一输入**（`engine/llm/scoring.py` 取 `merged_policy`），`dimensions` 只服务确认页展示、不参与打分——避免两套口径；
- `dimensions` 有默认空列表，旧录制回放与旧契约不破；LLM 未返回时由 `_fallback_dimensions(policy)` 从 `merged_policy` 的权重句式（`内容切题40%+代码质量35%+…` / `内容40/结构30/…`）反解 name/weight，`criteria` 留空；
- 迁移 `c7c265e5ed34`：`scoring_contracts.dimensions` 为**可空 JSON**，upgrade/downgrade 均可逆（临时库演练通过后落生产库）。

### 8.2 确认页信息层级（老师视角）

| 层级 | 内容 | 理由 |
|---|---|---|
| 主视觉 | **评分维度表**：维度 / 权重 / 评分要点 / 本次调整；表下「权重合计 X%」（≠100 橙色提示） | 老师关心的就是「怎么给分」，表格可逐行核对 |
| 次要 | 元信息一行（作业性质/严厉度/基础分/特征词/其他要求）+ 一句严厉度与基础分口径解释 | 原 5 行 Descriptions 信息密度低且术语费解 |
| 折叠 | 「查看完整契约文本（评分时发给模型的实际文本）」 | 保留可追溯性，不占主位 |

回退：`dimensions` 为空（旧契约）→ 走原样式（`merged_policy` 段落 + 调整 Tag），不出现空表格。
