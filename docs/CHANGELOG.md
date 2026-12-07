# 更新日志

> 降序（最新在顶）。进行中版本标「（进行中，未发布）」。

## v0.3.0 - （进行中，未发布）

### 已完成交付

- 2026-12-07 **架构** LLM 判断内核切换 Pi Coding Agent（D-35 加壳架构，用户拍板修订 D-33「不引入 Pi」）：call_llm 签名不变、实现下沉 pi_client.py——每生一次性 `pi --mode json --no-session --no-tools --offline` 子进程（纯判断器无执行面），禁令式 system prompt + JSON 填空骨架双通道锁 schema（TypeAdapter 兼容 list[str]），看门狗墙钟超时杀进程树，错误两码归一，LlmCall 留痕 token 取 Pi usage；vision 多图分批每批 ≤4 张逐批校验合并（多图超时根治）；测试模式 A（respx）迁移为 mock call_pi（383 passed 零删除）。**批次 34 三轮迭代实跑：70/70 零失败**（均分 97.3，上轮 16 名命令行太长失败学生全出分 93~100），缺交 10 口径不变。Windows 实测四坑固化注释（POSIX system-prompt 静默丢失/参数换行符破坏边界/温式约束被无视/**命令行 32K 上限**→user prompt 改走 stdin）。commits 3237b82/07c8d0c/83db1ef/c9e8421
- 2026-12-07 **修复** PDF 文本解析接 pdftotext（3237b82）：markitdown 桩致 PDF 正文恒空，批次 34 两名学生（马虎 3038 字/杨少杰 24001 字含真实 GitHub 仓库）完整报告被误判「文档无文本」封顶 60 的根因修复；Windows 版 pdftotext stdout 模式返空改文件模式

## v0.2.0 - （进行中，未发布）

### 已完成交付

- 2026-12-04 **文档** v0.2.0 文档收口：product delta 补 FR-V020-08~13/AC-V020-07~12 并修正批次 34 实测数字（73 下载/70 附件/缺交 10）；ROADMAP 勾选已完成项并改写 v0.3.0 方向（Pi 不引入，D-33）；decision-log 补 D-32（UI 仿雨课堂）/D-33（Pi 四冲突不引入）/D-34（Ark 凭证轮换）；testing-strategy 补 L4 批次 34 锚点（66 出分/4 vision 超时/均分 93.7/383 passed）；architecture 补缓存层小节（后端 TTL + 前端 SWR）
- 2026-11-30 **验证** 雨课堂导入批次全流程真 LLM 实跑（P-037 / 批次 34，实验一）：重导入 73 份提交（70 份可解析附件，缺交 10 人口径与导入锚点一致）→ 编程类/宽松/基础分 60 契约（维度 40/30/20/10）→ 70 人逐生批改。结果：**66 人成功出分、4 人失败、缺交 10 人**；均分 93.7（60~98），正常态「报告+仓库(未核验)」62 人、封顶 3 人、复核异常 4 行；llm_calls 留痕 105 次（契约 2/vision 37/评分 66）。**已知问题**：4 名多图学生（8/14/20 张内嵌图）在新 plan/v3 端点 vision 读图时 70~96 秒超时 `llm_bad_output`，文本评分链路不受影响，待 vision 分批读图改造后针对性重跑
- 2026-11-30 **变更** LLM 端点迁移：原 Ark `coding/v3` API key 返回 401 失效 → 换 `plan/v3` 端点 + 新 key（本地 `.env`，gitignore 保护不入库）；直连 200 验证后重启，契约/评分链路恢复，多图 vision 超时为该端点能力差异（见上条已知问题）
- 2026-11-30 **修复** 步骤条按批次状态开放跳转（631a2a6）：原仅允许前序回跳、done 批次全跳，running/pending 时后续步骤（契约/批改/改分/统计）点不动；现 running/interrupted 可进进度页、done/failed 全步可点、pending 开放到契约页，各目标页保留数据缺失空态
- 2026-11-30 **修复** 批次列表名称按阶段智能落地（2ed46bb）：原点击批次名固定跳「上传材料」第一步，批改中想看进度被带回上传页；现 running/interrupted→进度页、done/failed→结果页、pending 材料齐→契约页、材料不齐→上传页
- 2026-11-30 **性能** 考试详情页 SWR 缓存（P-044 / b29696b，383 passed）：detail 重聚合加进程内 TTL 60s 缓存（实测热 0.008s vs 冷 6.35s，force=1 强刷）；前端 sessionStorage 命中零骨架秒出、后台静默刷新、失败保留内容；考试清单加会话缓存，详情/试卷页标题 1.2s 显示（原 4s）
- 2026-11-30 **性能** 可批改判定批量端点 + 双层缓存（P-043 / bab046d，378 passed）：原前端逐场串行判定导致批改/暂不支持按钮一场场蹦出、刷新全部重判；新批量端点一次返回全班判定 + 进程内 TTL 10min（热 0.009s vs 冷 7s），前端整体渲染 + sessionStorage 刷新即终态
- 2026-11-30 **性能** 试卷页轻端点 + 缓存（P-042 / b48be4e，371 passed）：原试卷预览调重聚合端点（连带全班 8 页统计，5.97s）；新 `GET /exams/{id}/paper` 只拉考题（0.77s，提速 7.7 倍）+ sessionStorage SWR（命中零骨架、强刷按钮、损坏降级）
- 2026-11-26 **新增** 学生表学院/行政班列 + 试卷预览双入口（P-041 / 32bf68a，368 passed）：详情页学生表现表补 department_name/tradition_class_name；新增雨课堂试卷预览页（sandbox iframe 渲染考题 HTML，CSP 隔离）与详情页「查看试卷」；契约页「打开试卷」按批次来源分流（雨课堂批次跳试卷页 / 手动批次走 assignment-content 端点读 docx 文本）
- 2026-11-26 **新增** 考试列表可批改标识 + 详情页一比一仿雨课堂 papersummary（P-040 / c28974d，363 passed）：gradable 轻端点探测主观题，驱动「批改」（主蓝可用）/「暂不支持」（灰禁用）按钮态；详情页重做为头部行 + 学生统计半圆环仪表盘 + 试卷统计（平均分/分数分布柱状图/未公布提示）+ 全班学生表现表（stats_user 分页形态拉全 80 人，未提交 7 人入表可筛选）
- 2026-11-26 **变更** 全站 UI 一比一仿雨课堂（P-039 / 7a803bb）：弃用 ProLayout 改自绘双区导航——70px 深色窄边栏（#31364D，头像圆 + 首页/批次列表图标导航）+ 白底顶栏（页面标题 + 雨课堂连接态绿点）；首页删历史批次卡改全屏渐变入口卡；班级列表仿工作台课程分组、考试列表仿教学日志条目卡；主题蓝 #0F55DF 单源接线；修 ExamListPage StrictMode 班级信息兜底失效
- 2026-11-25 **变更** 纯文字答案学生导入 + 批次名匹配键修正（P-036 / 93d7684）：无附件有答卷的学生（雨课堂到时自动代交空卷签名）生成 docx 进 zip，不再错标缺交；批次名取考试标题改用 courseware_id 匹配
- 2026-11-25 **验证** 雨课堂对接真链路 E2E 收口（P-032~035）：连接（JWT+cookie 双要素鉴权、扫码中转、会话快照库行权威）→ 班级/考试/详情/导入四独立路由页 → 一键导入三材料自动生成（04 班实验一：80 名单/73 完成/70 附件/缺交 10，含 3 空代交）→ 批次 pending 衔接既有契约流程；真链路连环修复 6 个真 bug（鉴权双要素/扫码误判/时间戳 int/offset 累积语义/courseware_id/快照权威）；352 passed

### 进行中

- 2026-11-24 **文档** v0.2.0 设计定稿落档：product 增量（FR-V020-01~06 / AC-V020-01~05：扫码连接 / 班级·考试选择 / 考试详情只读 / **一键导入三材料自动生成** / 批次来源标注）+ development（集成层 `app/integrations/yuketang/` 架构、**导入管线复用 parse 路径六页引擎零改动**、Step 1~6 拆解、脱敏 fixtures 测试策略）+ 三项决策落 decision-log（D-29 Cookie 获取=Playwright 扫码中转主路径+纯 HTTP 逆向实现期验证、D-30 动线/下载策略/名单自动生成）。设计依据全部来自 P-031 探查实测；**待用户评审后按 Step 1 拆卡派工**
- 2026-11-24 **规划 + 探查** v0.2.0 定版为**雨课堂对接**（D-2026-11-24-28 用户拍板；学情分析深化与个案 AI 深度复核后移 v0.3.0）。第一步接口探查（P-031 / #504，**全程只读纪律**）：登录态实测 + homework-statistics 参考对照，**班级 → 考试 → 提交 → 附件五步链路全部打通**——①`courses/list` 课程班级树；②考试清单双来源（`logs/teach` / `get_export_activities`，**exam_id == courseware_id**）；③`subj_problem_list` 主观题列表（考题 HTML 可直接作作业要求材料）；④`subj_user_list` 提交名单（学号/姓名/提交时间，与 zip 命名约定天然对齐）；⑤`correction` 附件 `fileUrl` 直接可下（端到端 docx 下载验证后临时目录即清理）。**数据形态结论：逐生拆分，无需适配大压缩包**；「批量下载」按钮走服务端异步导出任务（本次未触发=避免写副作用，实现阶段再评估）。探查报告：[development/v0.2.0/yuketang-api-recon.md](development/v0.2.0/yuketang-api-recon.md)

## v0.1.1 - 2026-11-24（已发布，tag `v0.1.1` → `050cef2`）

### 已完成交付

- 2026-11-24 **变更** 批改信息完整性三合一（P-029 / #501，决策 D-2026-11-23-27「**批改正确性优先于成本**」用户拍板）：批次 28 实测发现①评分模型只看正文前 1200 字摘要、②内嵌图靠另一层 vision 文字转述且上限 600 token——马林峰 10 张截图里的仓库地址在转述截断时丢失，判定回灌失败（批次 27 成功纯属运气），且评分模型看到的信息远少于原文。三项修复：**①评分正文摘要改取全文**（上限 8000 字，≥用户要求的 5000+；判定分档口径不变）；**②图理解改结构化输出**（`description + urls` 双字段，prompt 强制图中全部 URL 逐字原样回填——包括截图里显示的仓库地址；输出上限 600 → 1500 token；返回拼接「图中链接:」清单行，回灌判定逻辑零改动即可靠命中）；**③`llm_calls` 留痕补上批次归属**（此前 447 条记录全部无法归组，现评分/读图/契约合并三个环节全部落批次 id）。验收：**262 passed**（+10 用例，既有断言零删改）；批次 28 全量重跑实测：马林峰 88 → **96 分**，判定由「有报告·无仓库地址」转**「报告+仓库(未核验)」**并退出复核清单（截图地址被稳定识别）；其余 5 行判定不回退（覃祯獒/黄彦哲/田小「有报告·无仓库地址」不封顶、李旺旺/王星月「仅主页」封顶 60）；`llm_calls` 出现 batch_id=28 共 **26 行**（20 评分 + 6 读图），留痕可归组首次实证

- 2026-11-23 **变更** 契约确认后自动跳批改发起页（P-028 / #492，用户实时反馈「契约确认就应该自动到批改页面」）：原确认成功后停在契约页的「契约已确认」结果态、还要手动点「去发起批改」；现 `POST confirm` 成功后直接 `navigate` 到 `/batches/{id}/progress`（toast「契约已确认，请发起批改」），「已确认」结果态仅保留给**回访**已确认批次的契约页场景。纯前端改动（`ContractPage.tsx`），验收：tsc 通过、vite HMR 无报错

- 2026-11-23 **变更** 契约确认勾选并入第 2 步（P-027 / #491，用户实时反馈「第三个条例的勾选可以放在第二个的下面」）：原第 3 步只有一条「我已核对全部条款」勾选，单独占一步多一次「下一步」；现把确认门（警告 Alert + 勾选）移入第 2 步内容底部——评分维度表 → 权重合计 → 折叠完整文本 → **确认勾选**，三步流程并为两步，末步「提交」按钮语义不变（勾选 validator 不勾不提交 + 总 onFinish 仍叠 Modal.confirm 二次确认；未生成契约时不渲染勾选）。纯前端改动（`ContractPage.tsx`），验收：tsc 通过、vite HMR 无报错

- 2026-11-23 **变更** 契约确认页评分口径表格化（P-026 / #490，老师实测反馈「我更关注评分口径」）：第 2 步原来把 `merged_policy` 一整段塞进 Descriptions、外加一排看不懂的「维度调整」Tag，改为 ①**评分维度表格**为主视觉（维度/权重/评分要点/本次调整 + 「权重合计 X%」校验，≠100 橙色提示）；②元信息（作业性质/严厉度/基础分/特征词/其他要求）压成一行 + 一句人话解释（宽松=有证据即给分…/基础分=异常时只给该分并封顶）；③完整契约文本折叠到「查看完整契约文本（评分时发给模型的实际文本）」；④`dimensions` 为空自动回退旧样式。后端：契约合并新增结构化 `dimensions`（name/weight/criteria，权重和=100、criteria 体现严厉度与其他要求），LLM 未返回时从 `merged_policy` 权重句式正则兜底反解；`scoring_contracts` 新增可空 JSON 列 + 迁移 `c7c265e5ed34`（**临时库 upgrade→downgrade→upgrade 演练通过后落生产库**）。验收：**252 passed**（+8 用例，既有断言零删改）；真 LLM 实测（临时批次，测后已删）产出 **3 维度 / 权重和 100 / criteria 均非空**；前端 tsc + vite build 通过

- 2026-11-23 **变更** 结果页两表操作列统一为 **改分 → 预览 → 下载**（P-024 / #488，用户要求）：批改结果 Tab 原来只有「改分 / 下载作业」、复核清单只有「预览 / 下载」，现两表共用同一个 `renderActions` 渲染（文案、顺序、图标完全一致），抽最小公共行接口 `ActionRow` 让 `ResultRow`/`ReviewItem` 共用三个 handler（不整体组件化两套表格泛型，遵守 refactor-plan §C）；操作列宽 90/120 → **180**，顺带修掉「改分/下载换行挤压」的 v0.1.0 遗留视觉瑕疵；复核 Tab 内改分成功后额外刷新复核清单（避免行内显示旧分）。验收：tsc + vite build 通过、旧文案 `下载作业` 与 `失败不可改` 已清零。**行为变化提示**：失败行原显示「失败不可改」，现按「统一三项」展示——后端 `PATCH /api/grades/{id}` 本身允许改分并留痕，如需保留禁用口径可一行改回
- 2026-11-23 **修复** 未知 `/api/*` 路径不再回落 `index.html`（P-023 / #487，P-022 实测踩坑）：用户点「预览」时后端还是旧进程（无对应路由），未匹配的 `/api/*` 被 SPA 回落成 `index.html`（HTTP 200），前端解析不到 `ok:true` 就报「响应格式异常」——把「版本不一致/路由拼错」伪装成前端故障。修复：`main.py` 的 `spa_fallback` 对 `/api` 命名空间直接返回统一 JSON 404（`{"ok":false,"code":"not_found","message":"接口不存在: …"}`），非 `/api` 路径的静态文件/SPA 回落与路径穿越防护不变。验收：**244 passed**（+4 用例，既有测试零改动）；真机重启后实测 `/api/definitely-not-a-route` → 404 `application/json`、`/batches/27/results` → 200 `text/html`

- 2026-11-23 **新增** 复核清单站内作业预览（P-022 / #486，用户实测反馈「复核行要能下载或预览核验，倾向预览」）：复核清单每行新增「预览 + 下载」——预览弹窗展示**模型实际读取的内容**（同一解析管线重放的全文 + parse 阶段已落盘的内嵌图，可点击放大），并显示文件名/格式/正文长度/解析备注/文档判定，供老师对照核验判定是否成立；下载保留原文件（Word 排版）。后端两个**只读**端点：`GET /api/grades/{id}/preview`（主文件 copy 到 tempfile 后重放 `build_record`，`finally` 删临时目录；正文超 60000 字截断但 `text_len` 报全文真实长度；images 只列举 `_extracted` 既有的 `*-media-*`，**不创建任何文件**）与 `GET /api/grades/{id}/media/{filename:path}`（stem 前缀正则 + `relative_to` 目录限定；穿越/非图片名 400、不存在 404）；下载/预览共用抽出的 `_submission_or_404` / `_submission_file_or_404`。验收：**240 passed**（+11 用例，既有测试零改动）；真库实测：覃祯獒 preview 0.41s / text_len 2823 / images 0；马林峰 images **10** 张、媒体端点 200 `image/png` 80519B（PNG 文件头正确）；穿越 `%2e%2e%2f` 与非图片名均 400；preview 前后 `_extracted` 252 文件的 tree+mtime sha256 不变（不写盘）；前端 tsc + vite build 通过

- 2026-11-23 **验证** 批次 27 全量真 LLM 重批（76 生 / 约 20 分钟 / 0 失败）完成 v0.1.1 的 L4 锚点实测：封顶 7 → **2**、复核 7 → **5**、有 URL 69 → **71**（解析 76 不变），均分 86.9（60~96）。关键实证：①马林峰 10 张内嵌截图经 vision 回灌出仓库地址 → 判「报告+仓库(未核验)」90 分（**多模态读图改变判定的首次全链路实证**，此前仅单测覆盖）；②李海琦 `.doc`（实为 docx 改名）解析出 4932 字 + 仓库链接 → 96 分（原「格式未解析」消失）；③覃祯獒/黄彦哲/田小「有报告·无仓库地址」不封顶（86/82/82），李旺旺/王星月「仅主页」仍封顶 60。实测值已反填 `development/v0.1.1/testing-strategy.md §3`（用户确认批次 27 与批次 26 为同一批 76 份数据）

- 2026-11-23 **修复** 批改启动即整批 failed、且红叉无法自救（P-021 / #485，用户实测踩中）：症状 = 进度页 Steps 红叉 + 批次 failed + 重跑被 409 拒、且看不到失败原因。根因链：前端进度页一进页面就 `GET /api/batches/{id}/reconciliation`（**带写副作用**——`reconcile` 补/刷 Student 行并 commit），与批改线程 `parse_and_persist` 的逐生 INSERT 并发；批改线程整轮解析只在末尾 commit（长事务），MySQL InnoDB 默认 REPEATABLE READ 事务快照固定 ⇒ 看不见对账请求并发提交的学生行 ⇒ 判定「不存在」→ INSERT → 撞 `uq_student_batch_sid`（`Duplicate entry '27-202110120514'`）⇒ 线程异常 → 整批 failed。修复四项：①对账拆纯读 `compute_reconciliation`（GET 专用，零 DML）与写路径 `persist_reconciliation`（仅 parse/批改末尾调用），`GET /api/rosters/{id}` 同步改只读（全仓核查无「预览即落库」的下游依赖）；②`parse_and_persist` 的 Student INSERT 包 savepoint，撞同键时回滚保存点 + `SELECT ... FOR UPDATE` 当前读复用已有行（只吞同键冲突）；③`STARTABLE` 增加 `FAILED`（与 interrupted 同语义可重跑）；④`GET /progress` 透出 `error`，前端 failed 态用 Alert 展示原因、按钮改「重新批改（全量重跑）」。验收：**229 passed**（+8 用例，既有断言零删改）；真库实测对账 GET 前后 students 快照 sha256 一致（只读成立）、`POST /parse` 20.2s 成功 76/76/0、failed→start HTTP 200；前端 tsc + vite build 通过
- 2026-11-23 **新增** v0.1.1 中间产物清理（P-020 / #484）：①`parse_and_persist` 每次解析前 `rmtree(_extracted/)` 重建，重批不再叠加旧文件（实测批次 26 连续三次 parse 稳定在 **252 条目 / 45MB**；此前 91 条目是残缺目录，本轮首次真正完整解压：76 份学生文件 + **176 张内嵌图**分布在 32 份文档）；②`save_upload` 换扩展名重传时清同 kind 旧文件（`assignment.docx`→`assignment.pdf` 不再留孤儿，删除严格在原子落盘成功之后）；③`POST /parse` 补 **running 409 门**（本卡 rule ① 引入的 hazard：批改中 rmtree 会删掉线程正在读的解压产物）。验收：**221 passed**（+6 用例，既有断言零修改、`git diff` 测试删除行为空）
- 2026-11-23 **变更** 服务器部署验证后**按用户要求拆除**（D-2026-11-23-25）：镜像 `grading:v0.1.1`（384MB）构建成功、容器 healthy、卷挂载正确、alembic 在 head、`/api/batches` 查出批次 26 全部 76 份；随后删除容器/镜像/卷/`/opt/grading`/临时包，8000 端口释放。既有业务复检全部正常（视无界 80 / yue1-proto 8090 / MySQL 76 条评分）。部署产物（Dockerfile / docker-compose.yml / `.env.example` / 根 README / 同域托管）保留在仓库
- 2026-11-23 **新增** 部署形态与发布收口（D-2026-11-23-24）：`Dockerfile`（python3.11-slim + antiword + 可选 LibreOffice，非 root、data 目录预建、apt/pip 换阿里云源）+ `docker-compose.yml`（8000 端口 / 命名卷 / host-gateway / healthcheck）+ `app/main.py` **前端同域静态托管**（条件注册：`static/` 存在时 `/api/*` 走路由、其余 SPA 回落 index.html；缺失时自动跳过，215 测试不受影响）+ 根 `README.md` 部署手册（三种形态：Docker / nginx 反代 / 裸机）+ `backend/.env.example`
- 2026-11-23 **验证** 本地发布收口三项：①`alembic downgrade -1` → `upgrade head` **往返演练通过**（在临时库 `grading_migtest` 上做，`students.status` 列删→加、11 表完整，**未触碰生产库**）；②前端 `dist` 由 FastAPI 同域托管实测通过（`/` → index.html、`/api/health` → JSON、`/batches/26/results` → SPA 回落 200、`/assets/*.js` → 3.7MB）；③215 passed 保持全绿
- 2026-11-21 **重构** v0.1.1 Step 12 公共组件抽取降耦实施完成（P-017 / #472，纯重构行为零变更）：前端 `hooks/useBatchStatus`（3 页重复 effect 收敛）+ `hooks/usePolling`（双启动路径与双 2000 收敛，卸载 clearInterval 统一）+ `shared/errorMessage`（22 处错误文案 → `errText`，消灭 `as Error & {code?}` 逃逸断言 → `isApiErrorCode`+`ErrorCode`）+ `api/{batches,contracts,grades,uploads}.ts` 端点层（26 处手拼 URL 收敛、导出逻辑两份 → `exportBatchXlsx` 且统一 `preferDisposition=true`）+ `components/PageState` + BatchListPage 重命名去重；后端 `app/repo.py`（404 单源，替代两份同名函数 + 5 处手写）+ `app/constants.py`（状态/分数常量单源，`"running"` 6 处收敛）+ `services/file_response.py`（RFC5987 单源）+ `_materials_dict` + `config.data_root()` 单源。验收：215 passed 全绿、`tests/` 零触碰、tsc 严格模式 + vite build、六页浏览器实测、12 端点 + 2 下载 + 4 个 404 API 冒烟
- 2026-11-21 **修复** 契约页重试退路：`ContractPage` 的 `window.location.reload()` → 重新拉契约的 loader（整页重载绕过 router、丢失已填表单，且重载并不能修好真实原因）。本卡唯一可见行为变化
- 2026-11-20 **新增** v0.1.1 Step 9~11 判定精化三合一实施完成（P-016 / #470）：215 passed（原 178 基线断言一条未改，仅 8 处 `score_one` 调用补 `capped=` 实参 + 新增 37 用例）。三项：①docx 内嵌图 `word/media/*` 落盘（`_extract_docx_media`，单图 20MB/总量 100MB 护栏）并入 `rec.file`，planner `_image_paths` 零改动即可筛到；②判定细分「有报告·无仓库地址」+ **判定态与封顶态解耦**（新增 `is_capped()` 谓词，`is_normal` 语义不动）；③`.doc` 三级转换（改名 docx 嗅探 → antiword → soffice）+ **OLE2 签名门**（防 soffice 对损坏文件假成功）
- 2026-11-20 **修复** `.doc` 假成功漏洞：实测 `soffice --convert-to docx` 对任意字节（含伪造内容）都报成功并把原字节当正文 ⇒ 损坏 doc 会被当合法报告打分。加文件签名门（非 OOXML 非 OLE2 直接落兜底）；另发现学生把 docx 另存成 .doc（李海琦 226KB 文件头是 `PK\x03\x04`），加改名嗅探后该生额外拿到 4 张内嵌图
- 2026-11-20 **修复** 判定阈值口径错误：文档原稿写「正文中文字符数 ≥800 判报告完整」——实测覃祯獒原始 `text_len=2823` 但剥净 URL/空白后中文仅 746，按中文字符数会**继续封顶**，与「报告完整仅漏地址」事实相反。改为复用 `length_tier(text_len)` 的原始长度口径（该函数 docstring 本就定义如此）；连带修 `planner._record_to_dict` 的 `len(text_head)`（6000 截断会错档）→ 改取 `rec.text_len`
- 2026-11-20 **验证** 批次 26 七位异常学生按新口径逐个复核：封顶数 7 → **2**（仅李旺旺、王星月「仅主页」仍封顶）；覃祯獒/黄彦哲/田小转「有报告·无仓库地址」（进复核但不封顶）；马林峰 10 张内嵌图落盘（图里地址待 vision 回灌后转正常态）；李海琦 .doc 解析出 4932 字 + 仓库链接 → 正常态
- 2026-11-20 **文档** v0.1.1 product 增量 + development 四件套落档：新建 `product/v0.1.1/delta-v0.1.1.md`（FR-V011-01~03 / AC-V011-01~03，逐条声明取代的旧编号；v0.1.0 已 tag 发布故不追改其契约）；新建 `development/v0.1.1/`（architecture 增量含判定态与封顶态解耦设计、task-breakdown Step 9~14、testing-strategy 76 份双栏锚点、release-checklist 含 v0.1.0 六项欠账、refactor-plan 降耦清单）
- 2026-11-20 **审查** 前后端耦合度专项审查（前端 6 页 2757 行 + 后端 38 文件，结论全部带 file:line 证据）：前端 6 类重复（3 页逐字重复的批次状态 effect、22 处错误文案、导出逻辑两份、轮询双启动路径与双 2000、错误码逃逸断言、重命名同文件两遍）；后端 5 类（同名 404 函数两份 + 5 处手写、RFC5987 构造两份、materials dict 两份、`"running"` 字面量散落 6 处、storage data 根三处）。抽出 refactor-plan.md，含 6 项 P0 + 6 项 P1 与 **9 项「明确不做」**（防过度抽取：三套状态 Tag 枚举域不同、`AntdApp.useApp()` 受 AntD 上下文限制、ProTable 两套泛型、上传串行链是事故防线等）
- 2026-11-20 **发布** v0.1.0 打 tag 并推送 GitHub（github.com/didiyal/homework-grading）

### 已知问题

- **LLM 非确定性评分波动**：同一份作业重跑分数可能不同（模型特性）。验收锚点只核对数量级（异常分类计数、封顶人数），不逐分对齐；老师改分是最终裁决。
- **串行批改耗时**：76 份约 20 分钟（LLM 逐生串行调用，一期不并发以避免限流）。并发化排在 v0.3.0。
- **零鉴权 + CORS `allow_origins=["*"]`**：当前版本无登录，**仅限内网试用**，不得公网裸奔；v0.2.0 加 token 门。
- **`.doc` 转换依赖外部工具**：antiword / LibreOffice 缺失时该格式落「格式未解析」并封顶基础分（不报错中断）；容器镜像默认只装 antiword（需保留内嵌图时用 `--build-arg WITH_LIBREOFFICE=true`）。
- **`--workers 1` 不可改**：进程内 `_ACTIVE` 防双开 + daemon 线程模型，多 worker 会让同一批次被各起一条批改线程。
- **前端表格两处视觉瑕疵（v0.1.0 遗留，非阻塞）**：结果页操作列 `width:90` 导致「改分/下载作业」换行挤压；统计页分数段图 y 轴自动上限偏高（柱值小时视觉不显）。列入 P2 待修。
- **磁盘占用按批次增长、无自动回收**：单批次实测量级 **zip 22MB + 解压产物 45MB ≈ 67MB/批**（76 人规模；其中内嵌图 176 张 / 22MB）。v0.1.1 已让 parse 前自动清空 `_extracted/` 重建，重批不再叠加；但仍无磁盘水位检查、无软删除/回收站、导出件按日期累积且无单删端点——回收只能靠删批次（不可恢复）。一学期 3 班 × 10 次作业约 2GB。
- 2026-11-21 **重构** v0.1.1 Step 12 公共组件抽取降耦实施完成（P-017 / #472，纯重构行为零变更）：前端 `hooks/useBatchStatus`（3 页重复 effect 收敛）+ `hooks/usePolling`（双启动路径与双 2000 收敛，卸载 clearInterval 统一）+ `shared/errorMessage`（22 处错误文案 → `errText`，消灭 `as Error & {code?}` 逃逸断言 → `isApiErrorCode`+`ErrorCode`）+ `api/{batches,contracts,grades,uploads}.ts` 端点层（26 处手拼 URL 收敛、导出逻辑两份 → `exportBatchXlsx` 且统一 `preferDisposition=true`）+ `components/PageState` + BatchListPage 重命名去重；后端 `app/repo.py`（404 单源，替代两份同名函数 + 5 处手写）+ `app/constants.py`（状态/分数常量单源，`"running"` 6 处收敛）+ `services/file_response.py`（RFC5987 单源）+ `_materials_dict` + `config.data_root()` 单源。验收：215 passed 全绿、`tests/` 零触碰、tsc 严格模式 + vite build、六页浏览器实测、12 端点 + 2 下载 + 4 个 404 API 冒烟
- 2026-11-21 **修复** 契约页重试退路：`ContractPage` 的 `window.location.reload()` → 重新拉契约的 loader（整页重载绕过 router、丢失已填表单，且重载并不能修好真实原因）。本卡唯一可见行为变化
- 2026-11-20 **新增** v0.1.1 Step 9~11 判定精化三合一实施完成（P-016 / #470）：215 passed（原 178 基线断言一条未改，仅 8 处 `score_one` 调用补 `capped=` 实参 + 新增 37 用例）。三项：①docx 内嵌图 `word/media/*` 落盘（`_extract_docx_media`，单图 20MB/总量 100MB 护栏）并入 `rec.file`，planner `_image_paths` 零改动即可筛到；②判定细分「有报告·无仓库地址」+ **判定态与封顶态解耦**（新增 `is_capped()` 谓词，`is_normal` 语义不动）；③`.doc` 三级转换（改名 docx 嗅探 → antiword → soffice）+ **OLE2 签名门**（防 soffice 对损坏文件假成功）
- 2026-11-20 **修复** `.doc` 假成功漏洞：实测 `soffice --convert-to docx` 对任意字节（含伪造内容）都报成功并把原字节当正文 ⇒ 损坏 doc 会被当合法报告打分。加文件签名门（非 OOXML 非 OLE2 直接落兜底）；另发现学生把 docx 另存成 .doc（李海琦 226KB 文件头是 `PK\x03\x04`），加改名嗅探后该生额外拿到 4 张内嵌图
- 2026-11-20 **修复** 判定阈值口径错误：文档原稿写「正文中文字符数 ≥800 判报告完整」——实测覃祯獒原始 `text_len=2823` 但剥净 URL/空白后中文仅 746，按中文字符数会**继续封顶**，与「报告完整仅漏地址」事实相反。改为复用 `length_tier(text_len)` 的原始长度口径（该函数 docstring 本就定义如此）；连带修 `planner._record_to_dict` 的 `len(text_head)`（6000 截断会错档）→ 改取 `rec.text_len`
- 2026-11-20 **验证** 批次 26 七位异常学生按新口径逐个复核：封顶数 7 → **2**（仅李旺旺、王星月「仅主页」仍封顶）；覃祯獒/黄彦哲/田小转「有报告·无仓库地址」（进复核但不封顶）；马林峰 10 张内嵌图落盘（图里地址待 vision 回灌后转正常态）；李海琦 .doc 解析出 4932 字 + 仓库链接 → 正常态
- 2026-11-20 **文档** v0.1.1 product 增量 + development 四件套落档：新建 `product/v0.1.1/delta-v0.1.1.md`（FR-V011-01~03 / AC-V011-01~03，逐条声明取代的旧编号；v0.1.0 已 tag 发布故不追改其契约）；新建 `development/v0.1.1/`（architecture 增量含判定态与封顶态解耦设计、task-breakdown Step 9~14、testing-strategy 76 份双栏锚点、release-checklist 含 v0.1.0 六项欠账、refactor-plan 降耦清单）
- 2026-11-20 **审查** 前后端耦合度专项审查（前端 6 页 2757 行 + 后端 38 文件，结论全部带 file:line 证据）：前端 6 类重复（3 页逐字重复的批次状态 effect、22 处错误文案、导出逻辑两份、轮询双启动路径与双 2000、错误码逃逸断言、重命名同文件两遍）；后端 5 类（同名 404 函数两份 + 5 处手写、RFC5987 构造两份、materials dict 两份、`"running"` 字面量散落 6 处、storage data 根三处）。抽出 refactor-plan.md，含 6 项 P0 + 6 项 P1 与 **9 项「明确不做」**（防过度抽取：三套状态 Tag 枚举域不同、`AntdApp.useApp()` 受 AntD 上下文限制、ProTable 两套泛型、上传串行链是事故防线等）
- 2026-11-20 **发布** v0.1.0 打 tag 并推送 GitHub（github.com/didiyal/homework-grading）

## v0.1.0 - 2026-11-20（已发布）

### 已完成交付

- 2026-11-20 **变更** 仓库清理：gitignore 补 `.zcode/` 与 `projectTest/`（工作区工具与 2.3G 测试素材不入库）、清 13 处 `__pycache__`、删调试 dump 与旧导出件；追踪文件 106 个
- 2026-11-20 **复核** 7 位异常学生逐个审查（周子皓超链接修复后）：判定准确性 7/7（格式未解析 1/仅主页 2/无仓库 4 均符合口径），但发现两类漏判场景→ROADMAP v0.1.1：docx 内嵌图片走 vision（马林峰 10 张截图含仓库地址）、判定细分「有报告·无仓库地址」
- 2026-11-19 **新增** frontend-design.md（大厂设计调研实抓核验：antd 5.29.3 红线+五页组件映射+theme tokens）并提交 frontend 骨架卡（React18+AntD5 六页全量，PM 四项验收）；后端 P0 修补卡（批次列表/删除/重命名+parse 后自动对账，166 tests）
- 2026-11-19 **变更** 目录迁移：backend/frontend 迁入统一 workspace/（git mv 保留历史）
- 2026-11-19 **新增** E2E 全链路实测 76 份真实批次（软件工程3班实验一，~20 分钟真 LLM 批改，0 失败；分布 74.9 均分/9 人封顶与 skill 口径一致）；用户实测反馈驱动 4 张修补卡：
  - 上传页新建批次状态残留（RoutedPage key 重挂载）+ 单材料删除重传（DELETE /api/uploads/{id}/{kind}）
  - new 流程连续上传竞态（batchIdRef+串行链，三份必落同一批次；连带消灭 MySQL 死锁 1213）
  - 结果页全员误标异常（前后端统一 base_only 权威判定，替换 doc_status!=='正常' 永真误判）+ done 批次进度回看 0/0（read_progress done 态回填，P-007）
  - 契约页点击无反应（StepsForm children 必须用 StepsForm.StepForm，div 壳无 BaseForm 实例）；上传页拖拽假成功（受控回显过滤 uploading 条目）
  - StepBar v2（done 批次全步可点+finish 绿标题标色）+ 单生作业文件下载（GET /api/grades/{id}/submission-file，RFC5987 雨课堂原名）；全量 178 passed
- 2026-11-16 **新增** backend Step 0~4 五卡实施完成（骨架十表 ORM/上传门闩/花名册对账/引擎工具层移植/LLM 四函数+契约路由），全量测试 106 passed；依赖冲突锁定（pydantic-ai-slim 1.0.18/openai 2.14.0/otel 1.43.0）；GLM 真 key 待 Step 5 验收轮
- 2026-11-16 **新增** backend Step 5（固定计划执行器+后台线程+中断恢复，23 用例 L3 轨迹）、Step 6+7（结果改分留痕/复核单源/三 Sheet Excel/统计，22 用例）；全量 152 passed
- 2026-11-16 **新增** Step8 端到端真批改冒烟 11 项全通（上传→门闩→契约→confirm→start→progress→results→stats→export.xlsx）
- 2026-11-16 **变更** 修补卡 D-19/D-19a：LLM 统一 max_tokens+180s 超时+禁思考开关（Ark coding 模型长思考链 306s→8.5s 实测）；E2E 首轮暴露
- 2026-11-12 **新增** development/v0.1.0 四份文档：架构设计（双模式编排+7 工具层+判定分层+人审点+ER/API）、任务拆解（Step 0~8 对 FR）、测试策略（AC×18 地图+41 份回归基准）、发布检查清单；决策 D-17 引擎定案（Pydantic AI，Pi=TS 不可用/LangGraph 备选）
- 2026-11-12 **变更** CONTRIBUTING：development 层加第 4 份 architecture.md（论文素材源）
- 2026-11-12 **新增** product/v0.1.0 三件套（产品概述 / 功能需求 FR-V010-01~23 / 验收标准 AC-V010-01~17），product/current.md 指向 v0.1.0
- 2026-11-12 **新增** 项目协作记忆区 memory\（board/pipeline/pitfalls/archive，铁律「沟通不落盘」）；决策 D-13 引擎架构定案、D-14 文档节奏、D-15 记忆区落档
- 2026-11-12 建立 docs 文档体系骨架（参照 ctgu-models 四层结构 + 毕设扩展 academic/ 与 decision-log.md）
- 2026-11-15 **变更** testing-strategy.md 测试分层升级为四层测试金字塔（L1 组件确定性/L2 组件 LLM 格式/L3 轨迹过程/L4 终态质量锚点），依据业界 agent 测试共识（LangSmith/DeepEval/Anthropic）；LLM-as-judge 留 v0.3 评估
- 2026-11-11~12 需求挖掘 5 轮问答完成，结论落档 decision-log.md（18 条决策）
- 2026-10-28 克隆 homework-statistics 参考仓库并完成代码阅读（雨课堂下载 + 统计工具集）
