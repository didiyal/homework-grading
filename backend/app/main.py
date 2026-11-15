"""FastAPI 入口：应用实例、CORS、统一异常处理、路由注册。

统一响应包装：成功 {"ok": true, ...}；失败 {"ok": false, "code": .., "message": ..}。
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import ensure_data_dirs, get_settings
from app.db import SessionLocal, get_db  # noqa: F401  re-export 兼容旧引用
from app.errors import AppError  # noqa: F401  re-export 兼容旧引用
from app.models import Base
from app.routers import batches, contracts, roster, uploads

logger = logging.getLogger("grading")

settings = get_settings()
ensure_data_dirs()  # 启动即建 data/uploads 与 data/outputs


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


# —— 路由注册：三材料上传 + 批次门闩（Step 1）+ 花名册/对账（Step 2）+ 契约（Step 4）——
app.include_router(uploads.router)
app.include_router(batches.router)
app.include_router(roster.router)
app.include_router(contracts.router)
