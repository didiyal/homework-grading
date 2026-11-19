# v0.1.0 发布检查清单（release-checklist）

> 逐项勾选；全部通过方可发布 v0.1.0。测试依据见 [testing-strategy.md](testing-strategy.md)。

## 环境

- [ ] venv 与 `requirements.txt` 一致，解释器锁定（坑 #21：无多 Python 漂移）
- [ ] MySQL 连接通，Alembic 迁移升级到 head；回滚演练（ downgrade -1 ）通过
- [ ] LLM key 经环境变量注入（未硬编码、未入库）；GLM 端点连通冒烟通过
- [ ] `data/uploads` `data/outputs` 目录可写，磁盘余量足够一个批次（≥1GB）
- [ ] **uvicorn `--workers 1` 硬约束**（2026-11-16 审查 P2#4）：`_ACTIVE` 进程内防双开 + daemon 线程模型——多 worker 会双开批改线程，必须写入部署文档
- [ ] 零鉴权 + CORS `allow_origins=["*"]` 仅限内网试用（2026-11-16 审查 P2#5）：部署文档注明「不得公网裸奔」，v0.2 加 token 门

## 功能验收（AC 全量）

- [ ] AC-V010-01~04：上传校验与批次门
- [ ] AC-V010-05~07：对账与契约二次确认（含维度调整可见）
- [ ] AC-V010-08~09, 13a：40 份进度全程 / 失败隔离 / 完成跳转
- [ ] AC-V010-10~14：判定分层 / 仓库核查 / 读图 / 评分兜底 / 多份合并
- [ ] AC-V010-15~17：高亮与改分留痕 / 三 Sheet 导出 / 统计一致
- [ ] 41 份回归批次：解析数/URL 数/仅基础分行数/复核行数与 skill 实测锚点一致

## 一致性

- [ ] 版本号三处同步：`ROADMAP.md` ↔ `product/current.md` ↔ `development/current.md`
- [ ] CHANGELOG v0.1.0 条目完整（新增/修复/已知问题）
- [ ] decision-log 无未落档的本版决策
- [ ] memory/board.md 里程碑勾选、pipeline P 卡归档

## 发布物

- [ ] 后端启动命令与 `.env.example` 写入 README
- [ ] 前端构建产物可部署（本机试用形态）
- [ ] 已知问题清单（LLM 非确定性评分波动、串行批改耗时上限）记录于 CHANGELOG
- [ ] 回滚方案：数据库 downgrade + 上一版代码 tag 可用

## 签收

- [ ] 用户试用确认（合作老师口径）
- [ ] 打 tag `v0.1.0`
