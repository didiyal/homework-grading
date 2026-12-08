# 课程作业批改学情分析系统

> 《基于多模态大模型与智能Agent的课程作业批改学情分析系统设计与实现》——三峡大学 2023 级毕业设计
>
> v0.3.0（雨课堂对接 + 全站雨课堂式 UI + Pi Agent 加壳架构）

批量作业批改系统：①手动上传（作业要求 + 提交 zip + 花名册）或②长江雨课堂对接（扫码连接 → 选班选考 → 一键导入三材料自动生成）；契约配置（LLM 合并 + 二次确认门）→ 批改（docx/pdf 解析、判定分层、vision 多图分批读图、Pi Agent 评分）→ papersummary 式详情/结果改分 → Excel 三 Sheet 导出 + 统计报表。

## 一、仓库结构

```text
workspace/
  backend/                 FastAPI + SQLAlchemy 2 + Pi Coding Agent 子进程（LLM 判断内核）
    app/                   main.py  config.py  errors.py  db.py  repo.py  constants.py
      routers/             uploads / batches / roster / contracts / results / export
      services/            grading_runner / reconciliation / review / storage / file_response
      engine/{tools,llm,planner}/   parse_zip(docx/pdf/pdftotext) / doc_status / repo_check / build_excel / stats_report
                                    contract_merge / scoring / image_understand / provider(Pi 子进程) / pi_client
      integrations/yuketang/        雨课堂对接：扫码中转 auth / 双要素鉴权 client / 六端点 api / 导入管线 importer
      models/              Batch / Student / Submission / Grade / GradeRevision /
                           ScoringContract / Roster / RosterStudent / BatchStat / llm_calls
    alembic/               迁移脚本
    tests/                 单元 + 集成（383 passed）
  frontend/                React 18 + Vite + AntD 5.29.3（全站雨课堂式 UI：窄边栏/顶栏/渐变卡，主蓝 #0F55DF）
    src/{api,hooks,shared,components,pages}/   封面分流 / 雨课堂四页 / papersummary 详情 / 试卷预览 / 三页 SWR 缓存
docs/                      四层文档（ROADMAP / CHANGELOG / product / development）
memory/                    多 Agent 协作记忆区
```

## 二、环境要求

| 组件 | 版本 | 说明 |
|---|---|---|
| Python | 3.11+ | 本机开发用 3.10+ 亦可；**容器镜像用 3.11** |
| MySQL | **5.7** | 注意 5.7 不支持 CHECK 强制与函数默认值，迁移脚本已按此约束写 |
| Node.js | **22.19+** | 前端构建 + **Pi Coding Agent 运行时**（npm 全局装 `@earendil-works/pi-coding-agent`） |
| Pi Agent | 1.5+ | LLM 判断内核（headless `--mode json` 子进程；模型/端点在 `~/.pi/agent/models.json` 配 OpenAI 兼容 provider） |
| LibreOffice | 任意 | `.doc` / `.wps` 转换（可选；缺失时该格式落「格式未解析」兜底） |
| antiword | 任意 | `.doc` 纯文本快路（可选，同上） |

## 三、本地开发

### 3.1 后端

```bash
cd workspace/backend
python -m venv .venv
.venv/Scripts/activate          # Windows；Linux/macOS 用 source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env            # 填入真实 DATABASE_URL / LLM_API_KEY
alembic upgrade head            # 建表（十张表）

uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

> **`--workers 1` 是硬约束**：批改线程用进程内 `_ACTIVE` 字典防重复启动，多 worker 会让同一批次被各起一条线程。

### 3.2 前端

```bash
cd workspace/frontend
npm install
npm run dev                     # dev 代理 /api → 127.0.0.1:8000（vite.config.ts）
npm run build                   # 产物在 dist/
```

### 3.3 测试

```bash
cd workspace/backend
.venv/Scripts/python.exe -m pytest -q      # 期望 383 passed
```

## 四、部署

### 4.1 单机 Docker 部署（推荐；服务器 80 被占用时用 8000）

```bash
cd workspace/backend
mkdir -p static && cp -r ../frontend/dist/* static/   # 前端产物并入镜像（同域，免 CORS）

cp .env.example .env
# 关键：容器内访问宿主机 MySQL 时，DATABASE_URL 的 host 写 host.docker.internal
#   DATABASE_URL=mysql+pymysql://grading:<password>@host.docker.internal:3306/grading_v01?charset=utf8mb4

docker compose up -d --build
docker compose exec app alembic upgrade head          # 首次建表；已有库可跳过
curl http://127.0.0.1:8000/api/health                 # {"ok":true,...}
```

服务访问：`http://<服务器IP>:8000/`（前端与 API 同端口，无需反向代理）。

**持久化**：`grading-data` 卷挂载到容器 `/app/data`（上传件 + 导出件）；容器重建不丢。

**更新版本**：`docker compose up -d --build` 重建即可，数据卷保留。

### 4.2 反向代理到 80/443（可选）

宿主机 nginx 增加一段（不覆盖既有站点）：

```nginx
server {
    listen 80;
    server_name grading.example.com;

    client_max_body_size 210m;      # 上传上限 200MB + 余量

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 300s;    # 契约合并 LLM 调用最长 180s
    }
}
```

### 4.3 裸机部署（不用 Docker）

```bash
# 后端
cd workspace/backend && pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

# 前端：把 dist/ 内容拷到 backend/static/，由 FastAPI 一并托管（同域免 CORS）
mkdir -p static && cp -r ../frontend/dist/* static/ && systemctl restart grading
```

## 五、环境变量

见 [`workspace/backend/.env.example`](workspace/backend/.env.example)。要点：

- `DATABASE_URL`：MySQL 连接串（**容器内** host 用 `host.docker.internal`；**裸机**用 `127.0.0.1`）
- `DATA_DIR`：文件落盘根（相对路径锚定 `backend/`）
- `PI_BIN` / `PI_PROVIDER` / `PI_MODEL` / `PI_TIMEOUT`：Pi 子进程配置（provider/model 对应 `~/.pi/agent/models.json`，key 在该文件经环境变量插值，不入本仓）
- `LLM_*` 系列为旧直连实现遗留键（v0.3.0 起不读取，保留待清理）

## 六、已知约束与安全须知

- **零鉴权 + CORS `allow_origins=["*"]`**：当前版本无登录，**仅限内网试用**，不得公网裸奔；上云前必须加最小鉴权（持有雨课堂凭证后为硬约束）。
- **`--workers 1` 不可改**（见 §3.1）。
- **LLM 非确定性**：同一份作业重跑分数可能波动，属模型特性；锚点对照只核对数量级（异常分类/封顶人数），不逐分对齐。
- **Pi 子进程批改耗时**：70 份约 55 分钟（每生 2 次 Pi 子进程调用，串行）；并发化与 RPC 长驻在后续版本。
- **`.doc`/PDF 转换依赖**：antiword / LibreOffice / pdftotext 缺失时对应格式落兜底（不报错中断）。
- **Pi 模型输出非严格确定**：temperature=0 + 关 retry/compaction 下仍有小幅波动；系统以代码侧 clamp/封顶兜底，分数以批次末次为准。
- **评分契约二次确认门**：未确认契约时 `POST /start` 返回 403，属设计行为。

## 七、文档

| 层 | 入口 |
|---|---|
| 路线图 / 变更日志 | [docs/ROADMAP.md](docs/ROADMAP.md) · [docs/CHANGELOG.md](docs/CHANGELOG.md) |
| 产品契约 | [docs/product/current.md](docs/product/current.md)（v0.2.0 增量 FR-V020-01~13 + v0.1.1 增量 + v0.1.0 三件套） |
| 开发交付 | [docs/development/current.md](docs/development/current.md)（架构 / 任务拆解 / 测试策略 / 发布清单 / 降耦清单） |
| 决策记录 | [docs/decision-log.md](docs/decision-log.md) |

## 八、版本

当前 **v0.3.0**（v0.1.0/v0.1.1 已打 tag 发布；v0.2.0 雨课堂对接、v0.3.0 Pi 架构切换代码完成待 tag）。测试基线 **383 passed**；真链路锚点：批次 34 实跑 70/70 零失败（均分 97.3），缺交 10 口径与雨课堂一致。
