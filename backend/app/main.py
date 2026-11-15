"""FastAPI 入口：应用实例、CORS、统一异常处理、DB 引擎/会话注入。

统一响应包装：成功 {"ok": true, ...}；失败 {"ok": false, "code": .., "message": ..}。
"""
from __future__ import annotations

import logging
from typing import Iterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import ensure_data_dirs, get_settings
from app.models import Base

logger = logging.getLogger("grading")

settings = get_settings()
ensure_data_dirs()  # 启动即建 data/uploads 与 data/outputs

# —— 同步 SQLAlchemy 引擎 + 会话工厂 ——
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,   # 远程 MySQL：取连接前探活，防陈旧连接
    pool_recycle=3600,    # MySQL wait_timeout 内回收
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    """请求级会话依赖：用完即关。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class AppError(Exception):
    """业务异常：携带稳定 code 与人读 message，由全局处理器统一序列化。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


# —— 应用实例 ——
app = FastAPI(title="课程作业批改学情分析系统", version="0.1.0")

# CORS：开发期全放开（前端 Vite dev 端口不定）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,  # 与 allow_origins=["*"] 不兼容，开发期显式关闭
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    """业务异常 → 统一 JSON。"""
    return JSONResponse(
        status_code=exc.status_code,
        content={"ok": False, "code": exc.code, "message": exc.message},
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """兜底异常：打日志、不外泄堆栈细节。"""
    logger.exception("未处理异常：%s", exc)
    return JSONResponse(
        status_code=500,
        content={"ok": False, "code": "internal_error", "message": "服务器内部错误"},
    )


@app.get("/api/health")
def health() -> dict:
    """健康检查（Step 0 完成标志之一）。"""
    return {"ok": True, "app": "grading", "version": "0.1.0"}
