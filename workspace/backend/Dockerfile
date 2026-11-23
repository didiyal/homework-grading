# 课程作业批改学情分析系统 — 后端镜像（v0.1.1 部署收口）
# 单镜像同时承载 API 与前端 dist（同域，免 CORS / 免反向代理）
#
# 构建（在 workspace/backend 目录，需先把前端 dist 拷到 backend/static/）：
#   cd workspace/backend
#   mkdir -p static && cp -r ../frontend/dist/* static/
#   docker build -t grading:v0.1.1 .
#
# 运行：
#   docker run -d --name grading --restart unless-stopped \
#     -p 8000:8000 \
#     --env-file .env \
#     -v /opt/grading/data:/app/data \
#     grading:v0.1.1

FROM python:3.11-slim

# 可选：是否装 LibreOffice（.doc 的 soffice 转换路 + 内嵌图保留）
#   默认 false —— 镜像小约 1.2GB（服务器磁盘紧张时用这个）；
#   需要 soffice 路时：docker build --build-arg WITH_LIBREOFFICE=true ...
ARG WITH_LIBREOFFICE=false

# 时区（日志/时间戳与老师本地一致）
ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 系统依赖：
# - antiword：.doc 纯文本快路（真 OLE2 文件的主路径，必装，体积 ~2MB）
# - LibreOffice（可选）：soffice 转换路，用于保留 .doc 内嵌图
# - 字体与 locale：避免中文文件名乱码
# 换阿里云源：实测 deb.debian.org 38KB/s vs mirrors.aliyun.com 11.7MB/s（国内服务器差 300 倍）
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && apt-get update && apt-get install -y --no-install-recommends \
        antiword \
        fonts-noto-cjk \
        locales \
        $(if [ "$WITH_LIBREOFFICE" = "true" ]; then echo "libreoffice-writer"; fi) \
    && sed -i 's/# zh_CN.UTF-8/zh_CN.UTF-8/' /etc/locale.gen \
    && locale-gen zh_CN.UTF-8 \
    && rm -rf /var/lib/apt/lists/*

# 依赖层单独缓存：requirements 不变则复用
COPY requirements.txt .
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ \
        --trusted-host mirrors.aliyun.com -r requirements.txt

# 应用代码（.env 不进镜像——运行时用 --env-file 注入）
COPY app/ ./app/
COPY alembic/ ./alembic/
COPY alembic.ini .

# 前端 dist（构建前须已拷入 backend/static/）
COPY static/ ./static/

# 非 root 运行（沙箱化底线；data 卷由 compose/运行时挂载）
# 关键：先在镜像里建 /app/data 并 chown —— Docker 命名卷首次创建时会继承挂载点
# 的目录所有权；若挂载点不存在，卷由 root 建出，uid 1000 的进程会 PermissionError。
RUN useradd -m -u 1000 grader \
    && mkdir -p /app/data/uploads /app/data/outputs \
    && chown -R grader:grader /app
USER grader

EXPOSE 8000

# uvicorn 必须 --workers 1：进程内 _ACTIVE 防双开 + daemon 线程模型（release-checklist 硬约束）
# 多 worker 会让同一批次被两个 worker 各起一条批改线程。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
