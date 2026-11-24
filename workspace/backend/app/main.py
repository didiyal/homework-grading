"""FastAPI 入口：应用实例、CORS、统一异常处理、路由注册。

统一响应包装：成功 {"ok": true, ...}；失败 {"ok": false, "code": .., "message": ..}。
"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.config import ensure_data_dirs, get_settings
from app.db import SessionLocal, get_db  # noqa: F401  re-export 兼容旧引用
from app.errors import AppError  # noqa: F401  re-export 兼容旧引用
from app.models import Base
from app.routers import batches, contracts, export, results, roster, uploads, yuketang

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


@app.on_event("startup")
def recover_running_batches() -> list[int]:
    """服务重启恢复（FR-13 中断语义）：把所有 status=running 的批次标 interrupted。

    批改线程是 daemon 线程，随进程死亡；库里的 running 是「死亡运行态」。
    重启时标 interrupted 后批次可重新发起（start 的 STARTABLE 放行 interrupted）。
    返回被恢复的批次 id 列表（测试直接调用 = 等价 startup 事件）。
    """
    from app.services.grading_runner import recover_interrupted

    try:
        return recover_interrupted()
    except Exception:  # noqa: BLE001  库不可达时不阻断启动（后续请求按现有状态处理）
        logger.exception("启动恢复：running 批次标 interrupted 失败")
        return []


@app.get("/api/health")
def health() -> dict:
    """健康检查（Step 0 完成标志之一）。"""
    return {"ok": True, "app": "grading", "version": "0.1.0"}


# —— 路由注册：三材料上传 + 批次门闩（Step 1）+ 花名册/对账（Step 2）+ 契约（Step 4）
#      + 结果/改分（Step 6）+ 导出/统计（Step 7）+ 雨课堂（v0.2.0 Step 1+2）——
app.include_router(uploads.router)
app.include_router(batches.router)
app.include_router(roster.router)
app.include_router(contracts.router)
app.include_router(results.router)
app.include_router(export.router)
app.include_router(yuketang.router)


# —— 前端静态托管（同域部署，免 CORS；v0.1.1 发布收口新增）——
# 容器/单机部署时把前端 dist 拷到 backend/static/ 即可：/api/* 走上面路由，
# 其余路径回落到 index.html（SPA history 路由需要）。dist 不存在时（开发态）
# 自动跳过，不影响 API 服务。
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def spa_fallback(full_path: str) -> Response:
    """SPA 回落 / API 兜底：非 /api 路径优先命中真实文件，否则回 index.html。

    - `/api/*` 未命中任何路由时**不再回落 index.html**（P-023）：直接返回统一
      JSON 404（形状与既有 AppError 处理器一致），避免前端 client.ts 拿到 200
      HTML 后报「响应格式异常（缺少 ok:true）」，把「后端仍是旧进程/路由拼错」
      伪装成前端故障，抬高排查成本；
    - 本路由注册在最后——此前所有 /api 路由按注册顺序优先命中；
    - 非 /api 路径保持原行为：静态真实文件直出，其余回落 index.html。
    """
    if full_path == "api" or full_path.startswith("api/"):
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "code": "not_found",
                "message": f"接口不存在: /{full_path}",
            },
        )
    candidate = _STATIC_DIR / full_path
    try:
        resolved = candidate.resolve()
        in_dir = _STATIC_DIR.resolve() in resolved.parents
    except OSError:
        in_dir = False
    # 只放行 static 目录内的真实文件（防路径穿越）
    if full_path and in_dir and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(_STATIC_DIR / "index.html")


if _STATIC_DIR.is_dir():
    from fastapi.staticfiles import StaticFiles

    # 静态资源（/assets/*）：目录缺失时跳过挂载（防 dist 结构异常导致启动失败）
    if (_STATIC_DIR / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=_STATIC_DIR / "assets"), name="assets")

    # catch-all 必须最后注册（FastAPI 按注册顺序匹配，此前所有 /api 路由优先命中）
    app.add_api_route(
        "/{full_path:path}", spa_fallback, methods=["GET"], name="spa_fallback"
    )
