# pipeline — 活跃任务卡（完成即迁 archive/，上限 20）

> 卡片格式：id / 任务 / owner / 状态 / 产出落点 / 备注（≤1 条）。完成卡迁 `archive/2026-11.md`。

| id | 任务 | owner | 状态 | 产出落点 | 备注 |
|---|---|---|---|---|---|
| P-005 | 后端 P0 修补卡：批次列表/删除/重命名 + parse 后自动对账 | ZCode 指派 | ✅ 完成（agent 实施，PM 验收：166 passed + API 冒烟全通过） | backend/（commit 18896c3） | #389；冒烟覆盖级联删除/重命名清洗/非法 status 400 |
| P-006 | 前端骨架卡：React18+AntD5 六页全量 | ZCode 指派 | ✅ 完成（agent 实施，PM 验收：build 零报错 + 浏览器六页实测） | frontend/（commit 09fbd1c） | #389；契约 PUT 真 LLM 调用留给 E2E |
| P-007 | 后端小卡：done 批次 progress 0/0（read_progress 兜底未覆盖 done 态） | 待派 | 待命 | workspace/backend/app/services/grading_runner.py:140 | PM 验收发现；stats_report 覆盖进度快照后 done/total 归零 |
| P-008 | Step9：41 份实测批次回归 | 待派 | 待命 | docs/development/v0.1.0/testing-strategy.md §4 | 需老师真实提交包+花名册；锚点：解析 41/URL 33/仅基础分 8/复核 8 |
| P-010 | 上传页修补卡：新建批次状态残留（RoutedPage key 重挂载）+ 单材料删除重传端点/按钮 | ZCode 指派 | ✅ 完成（agent 实施，PM 验收：178 passed + build + 浏览器复测） | workspace/backend+frontend/（commit 66b1） | #440；用户实测反馈驱动 |
| P-011 | new 流程上传竞态修补：batchIdRef+串行链+地址保持 new（散批+MySQL 死锁 1213） | ZCode 指派 | ✅ 完成（agent 实施，PM 验收：178 passed+浏览器 6 轮连发实测同批次） | workspace/frontend/（commit 见 git log） | #440；用户实测反馈驱动；孤儿批次 13~24 已清 |
| P-012 | 用户实测两修：全员误标异常（base_only 权威判定统一前后端）+ done 批次进度 0/0 回填（P-007） | ZCode 亲修 | ✅ 完成（178 passed+API 验证 77/77+异常分布 6/2/1） | workspace/backend+frontend | #440；异常判定口径=base_only 单源 |
| P-013 | 用户需求：StepBar v2（done 全步可点+绿标色）+ 单生作业下载端点/按钮 | ZCode 亲修 | ✅ 完成（178 passed+API 200+浏览器截图验收） | workspace/（commit 0f7179d） | #440；docs 同步 CHANGELOG/ROADMAP/checklist/pitfalls |
| P-015 | v0.1.1 文档落档：product 增量（FR/AC-V011）+ development 五份（架构增量/Step9~14/76基线/发布清单/降耦清单）+ CONTRIBUTING 补丁落位规则 | ZCode 亲做 | ✅ 完成（PM 自做文档；一致性自检 + 链接核验通过） | docs/product/v0.1.1/ + docs/development/v0.1.1/ + 6 处同步 | 2026-11-20；降耦审查前端 6 类/后端 5 类，含 9 项「明确不做」防过度抽取 |
| P-016 | v0.1.1 判定精化三合一（内嵌图 vision + 判定细分封顶解耦 + .doc 解析，Step 9~11） | ZCode 指派 | ✅ 完成（agent 实施，PM 独立验收：215 passed + 原 178 断言零修改 + 真实数据回放 + 三项手工实测） | workspace/backend/app/（commit 待提交） | 2026-11-20；实施补两道门（OLE2 签名/改名 docx 嗅探）；阈值口径由中文数修正为原始 text_len |
| P-017 | v0.1.1 降耦重构（Step 12，P0×5 + P1×6） | ZCode 指派 | ✅ 完成（agent 实施，PM 独立验收：215 全绿 + tests 零触碰 + tsc/build + 六页浏览器实测 + 12 端点 API 冒烟） | workspace/（commit ca6434c） | 2026-11-21；22 处错误文案→errText、逃逸断言消灭、26 处 URL→端点层、双 2000→usePolling、404/RFC5987/状态常量各单源 |
| P-018 | v0.1.1 发布收口（Step 13~14）：.env.example + 根 README + downgrade 演练 + dist 部署验证 + 76 份锚点反填 | ZCode 亲做 | 待命 | 项目根 + docs/development/v0.1.1/release-checklist.md | 落收后打 tag v0.1.1 |
| P-009 | release-checklist 收口（v0.1.0 发布） | 待派 | 待命 | docs/development/v0.1.0/release-checklist.md | 前置：P-007 修复 + E2E 全链路（含契约 PUT 真 LLM） |
