# pitfalls — 坑点记录（append-only）

> 每条：日期 / 来源 / 坑 / 影响面。确认失效移入文末「已失效」节（不删除）。

## 活跃坑点

- **2026-11-19 / 用户复核周子皓案例 / docx 超链接目标 URL 必须双路提取**：学生把仓库地址写成 Word 超链接时，老式 HYPERLINK 字段（instrText）与新式 rels 外链的目标 URL 均不在可见文本中——python-docx p.text 与 markitdown 都只拼显示文本 ⇒ urls=[] ⇒ 误判「有报告·无仓库」封顶。配方：build_record 对 docx 追加 _extract_docx_links（instrText HYPERLINK 正则 + rels Target External 双保险）拼「链接: url」行，URL_RE 自然提取；后续接 pdf/odt 等格式时同思路。
- **2026-11-19 / 用户实测 / doc_status 正常态是语义名，禁止与字面「正常」比较**：前端异常判定与后端 stats 异常分类曾用 `doc_status !== '正常'`——但后端正常态返回「报告+仓库(未核验)/有报告」等语义名，永不相等 ⇒ 全员误标异常/异常分布吞掉正常行。配方：异常判定统一以 **base_only**（score_one 代码侧兜底权威标记）为准；doc_status 仅作展示列。
- **2026-11-19 / 用户实测 / pro-form StepsForm children 必须是 StepsForm.StepForm**：自定义 div 透传壳不是 BaseForm——formArrayRef 无注册实例，submit() 抛 TypeError 且被 submitter onClick 的 `void` 吞掉 ⇒ 点击无反应无报错。配方：每步 `<StepsForm.StepForm>`；pro-form 在 StepsFormWarp.StepForm 静态属性导出（源码 index.js L423）。另：IAB 浏览器实测绕过 AntD Upload 真实拖拽路径（fiber 直调 uploadFiles），UI 回显类改动验收必须含真实用户路径。
- **2026-11-19 / agent 实测 / new 流程连续上传必须串行化**：首传成功即 replaceState 换地址 → RoutedPage key 变化重挂载 → 在途上传被掐断、batchId=null 各自建批（76 份材料散落 3 批次事故）。配方：batchIdRef 承载批次号 + 上传串行链（promise 链 then(fn,fn)）+ 地址保持 new 直到门闩 navigate；串行化同时消灭并发 UPDATE 同批次行的 MySQL 死锁 1213。
- **2026-11-19 / PM 验收 / 受控 fileList 过滤 uploading 条目=拖拽假成功**：onChange 里过滤 `status==='uploading'` 会把 AntD 拖入即建的上传中条目受控清空，onSuccess 后条目已不存在 ⇒ 槽位永远空白（后端实际 200）。配方：受控回显保留全状态（仅剔 removed）；门闩齐备判定收紧为 `status==='done'` 才算数。
- **2026-11-19 / agent 交付 / SQLite 测试库默认关外键**：级联删除测试会假通过——conftest 必须 `PRAGMA foreign_keys=ON` 对齐生产 InnoDB（ondelete=CASCADE/SET NULL 才真实生效）。
- **2026-11-23 / P-020 实测 / 解压中间目录只写不清会无限叠加**：`parse_zip` 的 `extract_top` 只写文件、`makedirs(exist_ok=True)` 从不清理 ⇒ 重批时若提交包换了（学生改名、图片变少），旧文件永久残留，每轮只增不减。且「换扩展名重传」（`assignment.docx`→`assignment.pdf`）会生成新文件、旧文件不再被 DB 引用即成永久孤儿。配方：①`parse_and_persist` 调 `parse_zip` 前 `rmtree(_extracted/)` 重建（只清该子目录，绝不碰三材料原件）；②`save_upload` 在**原子 rename 成功之后**按 `{kind}.*` 前缀清同 kind 旧文件（顺序反了会在上传失败时删掉旧材料）。**副作用必查**：清目录后 `POST /parse` 必须补 running 409 门，否则批改中触发 parse 会删掉线程正在读的文件。
- **2026-11-20 / P-016 实施实测 / 外部转换工具的「成功」不可信，必须校验产物形态**：`soffice --convert-to docx` 对任意字节（含 `b"fake doc bytes"`）都返回成功并把原字节当正文吐出 ⇒ 损坏 .doc 会被当合法报告打分，「格式未解析」判据失效。另：学生会把 docx 另存成 .doc（实测李海琦 226KB 文件头是 `PK\x03\x04` 且含 `word/document.xml`），antiword 对它会报「不是 Word 文档」。配方：`.doc` 分支加两道前置门——①文件签名门（既非 OOXML 的 `PK\x03\x04` 也非 OLE2 的 `D0CF11E0` → 直接落兜底，不调外部工具）；②改名 docx 嗅探（是 docx zip 就走 python-docx 主路，还顺带拿到内嵌图）。**子进程返回码 0 ≠ 产物合法**。
- **2026-11-20 / P-016 阈值设计实测校正 / 判定阈值必须用「原始 text_len」不是「剥净后中文字符数」**：给「有报告·无仓库地址」定阈值时，若用剥净 URL/空白后的中文字符数 ≥800 判报告完整，覃祯獒（原始 2823 字但剥净后仅 746 中文）会被继续封顶，与「报告完整仅漏地址」的事实相反。配方：复用 `length_tier(text_len)`——该函数 docstring 本就写「按原文长度，含 URL/HTML 噪声」，是既定单源口径；不要新造第二套长度度量。另注意 `planner._record_to_dict` 若用 `len(text_head)`（截断 6000）会错档，必须取 `rec.text_len`。
- **2026-11-20 / P-016 实现 / 判定态与封顶态必须拆成两个正交标志**：v0.1.0 用 `status == "normal"` 一个布尔同时管「算不算异常」和「封不封顶」（`scoring.py:122` + `fixed.py:384`）⇒ 无法表达「进复核但不封顶」。配方：新增 `is_capped(status, mode)` 与 `is_normal` 并列（`is_normal` 语义不动，review/stats 依赖它）；封顶集 = 非正常集 − `{'有报告·无仓库地址'}`。`score_one` 加 `capped: bool | None = None` 参数（默认 None 内部回退旧口径，避免漏改调用方崩）。
- **2026-11-12 / skill BOUNDARY-ISSUES #21 / 多 Python 共存依赖漂移**：本机多解释器依赖不一致，prereq 检查输出 `USE_PYTHON=<路径>` 后必须全程使用该解释器。影响：产品部署用 venv/requirements 锁定，杜绝系统级多解释器歧义。
- **2026-11-12 / skill 脚本实践 / 中文 Windows 子进程字节安全**：subprocess 捕获 bytes 后需 utf-8/replace 解码，默认 GBK 会崩。影响：后端所有子进程调用（git、解析器）统一字节安全封装。
- **2026-11-12 / homework-statistics 代码阅读 / 参考时不继承三坑**：①明文凭据硬编码+Cookie 打印（安全）②fastjson 1.2.6 历史漏洞（依赖）③总批改表表头与数据列错位、空目录 NPE（质量）。影响：接口链路参考重写时此三类问题列入 code review 检查项。
- **2026-11-12 / homework-statistics 代码阅读 / 文件名异常中断统计**：文件名不含 `-` 时 substring 抛异常中断全班统计；同生多文件相互覆盖。影响：新解析器对异常文件名跳过+记 parse_note，不中断；同生多份取正文最长并留痕（skill 已验证此策略）。

## 已失效

（暂无）
- **2026-11-12 / 用户评审 v0.1.0 FR / zip 内文件名不严格遵循「学号-姓名@时间戳#原名」**：实例（如 202210120520-闵宇凡-软件工程实验三.zip）证明学生常缺 @、改文件名；解析必须尽力模式+名单外兜底+可配置正则（skill 默认正则已兼容）。影响：FR-02 已按此修订（D-16），后续解析器实现不得假设文件名严格规范。
- **2026-11-12 / paper-search-pro skill 首跑验证 / 中文 Windows GBK 输出坑再现**：agent_search 的 json.dump 到 stdout 被 GBK 重定向截断（UnicodeEncodeError），且 PYTHONIOENCODING=utf-8 对此无效——必须 `python -X utf8`；另外 OpenAlex 匿名共享池 429 限流会随机打断（curl 直连 200 但 pyalex 连发即 429），稳定使用需在 `~/.paper-search-pro/config.yaml` 配 openalex_email 或 api_key（免费申请）；NSSD 中文源对无浏览器 UA 的请求返回 403。影响：后续跑该 skill 的标准姿势 = `python -X utf8` + crossref 兜底路径 + 配 openalex email。
- **2026-11-12 增补 / paper-search-pro / OpenAlex key 已配置但直测 helper 仍 429 的原因**：`search_works` 等 helper 不自动加载 config——必须先调 `openalex_helper.init_pyalex(load_config())` 把 key 挂到 pyalex 全局（agent_search 主入口会做，直接 import helper 单测时容易漏）。标准直测姿势：`load_config() → init_pyalex(c) → helper`；全链路跑通用 `python -X utf8 -m scripts.agent_search`。
- **2026-11-12 / 角色纪律（用户定，最高优先级流程坑）/ 主会话不亲手写开发代码**：ZCode 主会话 = 项目经理+技术负责人（论文流程/需求文档/代码审查）；开发实现一律 pipeline 建卡 → 指派 agent → 对照 FR/AC 验收 → 状态回写。违反即返工。
